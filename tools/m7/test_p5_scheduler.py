"""P5 scheduler, continuity, and benchmark metric tests."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.m7.render_scheduler import (  # noqa: E402
    QUALITY_TIERS,
    RenderScheduler,
    ShotTask,
    TierMismatchError,
    assert_single_tier,
    concatenate_videos,
    end_states_from_telemetry,
    split_document,
    verify_inter_shot_continuity,
)
from renderer.m7 import render_scheduler as scheduler_mod  # noqa: E402
from tools.m7.benchmark_render import (  # noqa: E402
    build_benchmark_report,
    compute_profile_metrics,
    probe_lavapipe,
    read_api_spend,
    write_benchmark_outputs,
)
from tools.m7 import benchmark_render as benchmark_mod  # noqa: E402


def _plan(tier: str, fps: int, durations: list[float], *, seed: int = 7, shot_seeds: dict[int, int] | None = None) -> dict:
    shots = []
    for index, duration in enumerate(durations):
        shot = {
            "shot_id": f"beat_{index}",
            "scene_id": "bay",
            "order": index,
            "duration": duration,
        }
        if shot_seeds and index in shot_seeds:
            shot["seed"] = shot_seeds[index]
        shots.append(shot)
    return {
        "version": 1,
        "episode_id": "episode_demo",
        "style_id": "cinematic_scifi",
        "production_profile": "cinematic",
        "render_tier": tier,
        "seed": seed,
        "fixed_fps": fps,
        "shots": shots,
        "continuity_checkpoints": [],
    }


def _stage() -> dict:
    return {
        "version": 1,
        "renderer": "godot3d",
        "episode_id": "stage_demo",
        "production_profile": "cinematic",
        "render_tier": "STANDARD",
        "seed": 3,
        "width": 1280,
        "height": 720,
        "fps": 24,
        "total_frames": 60,
        "actors": {
            "linlan": {"moves": [{"from": 24, "to": 60, "points": [[0, 0], [1, 1]]}]},
        },
        "captions": [{"from": 24, "to": 48, "text": "hello"}],
        "shots": [
            {"id": "wide_follow", "from": 0, "frames": 24, "scene_id": "bay"},
            {"id": "closeup", "from": 24, "frames": 36, "scene_id": "bay", "seed": 8},
        ],
    }


def _boundary(
    shot_id: str,
    *,
    end_pos: list[float],
    start_pos: list[float] | None = None,
    end_owner: str = "chen",
    start_owner: str = "chen",
    end_device: str = "offline",
    start_device: str = "offline",
) -> dict:
    row = {
        "shot_id": shot_id,
        "end_actor_states": {"linlan": {"position": end_pos}},
        "end_prop_states": {"sensor": {"owner": end_owner, "device_state": end_device}},
    }
    if start_pos is not None:
        row["start_actor_states"] = {"linlan": {"position": start_pos}}
        row["start_prop_states"] = {"sensor": {"owner": start_owner, "device_state": start_device}}
    return row


class SplitTests(unittest.TestCase):
    def test_quality_tiers_match_cinematic_profile(self) -> None:
        self.assertEqual(
            (QUALITY_TIERS["PREVIEW"]["width"], QUALITY_TIERS["PREVIEW"]["height"], QUALITY_TIERS["PREVIEW"]["fps"]),
            (640, 360, 15),
        )
        self.assertEqual(
            (QUALITY_TIERS["STANDARD"]["width"], QUALITY_TIERS["STANDARD"]["height"], QUALITY_TIERS["STANDARD"]["fps"]),
            (1280, 720, 24),
        )
        self.assertEqual(
            (QUALITY_TIERS["HIGH"]["width"], QUALITY_TIERS["HIGH"]["height"], QUALITY_TIERS["HIGH"]["fps"]),
            (1920, 1080, 24),
        )

    def test_render_plan_splits_into_half_open_shots_with_episode_seed(self) -> None:
        document = _plan("STANDARD", 24, [2.0, 1.5], seed=11, shot_seeds={1: 99})
        document["shots"] = [document["shots"][1], document["shots"][0]]
        document["shots"][0]["order"] = 1
        document["shots"][1]["order"] = 0
        first = split_document(document)
        second = split_document(document)
        self.assertEqual([task.to_dict() for task in first], [task.to_dict() for task in second])
        self.assertEqual([task.task_id for task in first], ["shot_001", "shot_002"])
        self.assertEqual(first[0].shot_id, "beat_0")
        self.assertEqual(first[0].start_frame, 0)
        self.assertEqual(first[0].end_frame, 48)
        self.assertEqual(first[1].start_frame, 48)
        self.assertEqual(first[1].end_frame, 84)
        self.assertEqual(first[0].seed, 11)
        self.assertEqual(first[1].seed, 99)
        self.assertEqual(first[0].fps, 24)
        self.assertEqual((first[0].width, first[0].height), (1280, 720))
        self.assertEqual(sum(task.frame_count for task in first), 84)

    def test_preview_and_high_tiers_use_profile_fps_and_resolution(self) -> None:
        preview = split_document(_plan("PREVIEW", 15, [2.0, 1.0], seed=4))
        high = split_document(_plan("HIGH", 24, [1.0], seed=4))
        self.assertEqual([(task.task_id, task.frame_count, task.fps) for task in preview], [
            ("shot_001", 30, 15),
            ("shot_002", 15, 15),
        ])
        self.assertEqual((preview[0].width, preview[0].height), (640, 360))
        self.assertEqual((high[0].width, high[0].height, high[0].fps), (1920, 1080, 24))
        self.assertEqual(high[0].start_frame, 0)
        self.assertEqual(high[0].end_frame, 24)

    def test_stage3d_uses_authored_frame_ranges(self) -> None:
        tasks = split_document(_stage())
        self.assertEqual(tasks[0].task_id, "shot_001")
        self.assertEqual((tasks[0].start_frame, tasks[0].end_frame, tasks[0].seed), (0, 24, 3))
        self.assertEqual((tasks[1].start_frame, tasks[1].end_frame, tasks[1].seed), (24, 60, 8))
        self.assertEqual(tasks[1].shot_id, "closeup")
        self.assertEqual(assert_single_tier(tasks), "STANDARD")

    def test_tier_fps_must_match_the_document(self) -> None:
        document = _plan("STANDARD", 24, [1.0])
        document["fixed_fps"] = 15
        with self.assertRaises(ValueError):
            split_document(document)


class TierTests(unittest.TestCase):
    def test_mixed_tiers_are_rejected_before_any_shot_runs(self) -> None:
        document = _stage()
        document["shots"][1]["render_tier"] = "PREVIEW"
        tasks = split_document(document)
        self.assertEqual({task.tier for task in tasks}, {"STANDARD", "PREVIEW"})
        with self.assertRaises(TierMismatchError) as caught:
            assert_single_tier(tasks)
        self.assertIn("PREVIEW", caught.exception.tiers)
        self.assertIn("STANDARD", caught.exception.tiers)
        calls: list[str] = []

        def runner(task: ShotTask, _workspace: object) -> dict:
            calls.append(task.task_id)
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            scheduler = RenderScheduler(Path(tmp), runner=runner)
            with self.assertRaises(TierMismatchError):
                scheduler.render(document, workers=2)
        self.assertEqual(calls, [])

    def test_assemble_rejects_mixed_signatures_of_the_same_label(self) -> None:
        with self.assertRaises(TierMismatchError):
            assert_single_tier([
                {"tier": "STANDARD", "width": 1280, "height": 720, "fps": 24},
                {"tier": "STANDARD", "width": 1280, "height": 720, "fps": 15},
            ])


class ResumeTests(unittest.TestCase):
    def test_resume_skips_valid_shots_and_reruns_a_bad_checksum(self) -> None:
        document = _stage()
        seen_workers: dict[str, int] = {}
        calls: list[str] = []

        def factory(max_workers: int):
            from concurrent.futures import ThreadPoolExecutor

            seen_workers["workers"] = max_workers
            return ThreadPoolExecutor(max_workers=max_workers)

        def runner(task: ShotTask, workspace) -> dict:
            calls.append(task.task_id)
            stage = json.loads(workspace.stage_path.read_text(encoding="utf-8"))
            self.assertEqual(stage["total_frames"], task.frame_count)
            self.assertEqual(stage["shots"][0]["from"], 0)
            self.assertEqual(stage["shots"][0]["frames"], task.frame_count)
            self.assertEqual(stage["seed"], task.seed)
            self.assertEqual(stage["fps"], task.fps)
            if task.task_id == "shot_002":
                self.assertEqual(stage["captions"], [{"from": 0, "to": 24, "text": "hello"}])
                self.assertEqual(stage["actors"]["linlan"]["moves"][0]["from"], 0)
                self.assertEqual(stage["actors"]["linlan"]["moves"][0]["to"], 36)
            else:
                self.assertEqual(stage["captions"], [])
                self.assertEqual(stage["actors"]["linlan"]["moves"], [])
            workspace.video_path.write_bytes(task.task_id.encode("ascii"))
            return {
                "video_path": str(workspace.video_path),
                "end_actor_states": {"linlan": {"position": [1.0, 0.0, 0.0]}},
                "end_prop_states": {"sensor": {"owner": "chen", "device_state": "offline"}},
            }

        def concat(paths, output: Path) -> None:
            output.write_bytes(b"|".join(path.read_bytes() for path in paths))

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            first = RenderScheduler(out_dir, runner=runner, concat_runner=concat)
            result = first.render(document, workers=2, executor_factory=factory)
            self.assertEqual(seen_workers["workers"], 2)
            self.assertEqual(result["rendered"], ["shot_001", "shot_002"])
            self.assertEqual(result["skipped"], [])
            self.assertEqual(result["tier"], "STANDARD")
            state = json.loads((out_dir / "render_state.json").read_text(encoding="utf-8"))
            for task_id in ("shot_001", "shot_002"):
                record = state["shots"][task_id]
                self.assertEqual(record["status"], "completed")
                self.assertEqual(record["attempts"], 1)
                self.assertGreaterEqual(record["elapsed_sec"], 0)
                self.assertEqual(record["sha256"], hashlib.sha256(task_id.encode("ascii")).hexdigest())
                self.assertTrue(Path(record["video_path"]).is_file())
                self.assertEqual(record["end_actor_states"]["linlan"]["position"], [1.0, 0.0, 0.0])
                self.assertEqual(record["end_prop_states"]["sensor"]["owner"], "chen")
            calls.clear()
            second = RenderScheduler(out_dir, runner=runner, concat_runner=concat)
            resumed = second.render(document, workers=2, executor_factory=factory)
            self.assertEqual(calls, [])
            self.assertEqual(resumed["skipped"], ["shot_001", "shot_002"])
            self.assertEqual(resumed["rendered"], [])
            state["shots"]["shot_001"]["sha256"] = "0" * 64
            (out_dir / "render_state.json").write_text(json.dumps(state), encoding="utf-8")
            third = RenderScheduler(out_dir, runner=runner, concat_runner=concat)
            repaired = third.render(document, workers=1, executor_factory=factory)
            self.assertEqual(calls, ["shot_001"])
            self.assertEqual(repaired["rendered"], ["shot_001"])
            self.assertEqual(repaired["skipped"], ["shot_002"])
            repaired_state = json.loads((out_dir / "render_state.json").read_text(encoding="utf-8"))
            self.assertEqual(repaired_state["shots"]["shot_001"]["attempts"], 2)
            self.assertEqual(repaired_state["shots"]["shot_002"]["attempts"], 1)
            self.assertEqual((out_dir / "episode.mp4").read_bytes(), b"shot_001|shot_002")


class ContinuityTests(unittest.TestCase):
    def test_clean_boundary_passes_within_tolerance(self) -> None:
        states = [
            _boundary("shot_001", end_pos=[1.0, 0.0, 2.0]),
            _boundary("shot_002", end_pos=[2.0, 0.0, 2.0], start_pos=[1.04, 0.0, 2.0]),
        ]
        report = verify_inter_shot_continuity(states, tolerance=0.05)
        self.assertTrue(report["ok"])
        self.assertTrue(report["checked"])
        self.assertEqual(report["boundaries"][0]["issues"], [])

    def test_broken_prop_ownership_is_detected(self) -> None:
        states = [
            _boundary("shot_001", end_pos=[1.0, 0.0, 2.0], end_owner="chen"),
            _boundary(
                "shot_002",
                end_pos=[1.0, 0.0, 2.0],
                start_pos=[1.0, 0.0, 2.0],
                start_owner="linlan",
            ),
        ]
        report = verify_inter_shot_continuity(states)
        self.assertFalse(report["ok"])
        issues = report["boundaries"][0]["issues"]
        self.assertEqual([item["kind"] for item in issues], ["prop_ownership"])
        self.assertEqual(issues[0]["prop_id"], "sensor")
        self.assertEqual(issues[0]["expected"], "chen")
        self.assertEqual(issues[0]["actual"], "linlan")

    def test_position_and_device_state_breaks_are_detected(self) -> None:
        states = [
            _boundary("shot_001", end_pos=[0.0, 0.0, 0.0], end_device="offline"),
            _boundary(
                "shot_002",
                end_pos=[0.0, 0.0, 0.0],
                start_pos=[0.2, 0.0, 0.0],
                start_device="online",
            ),
        ]
        report = verify_inter_shot_continuity(states, tolerance=0.05)
        kinds = {item["kind"] for item in report["boundaries"][0]["issues"]}
        self.assertEqual(kinds, {"actor_position", "device_state"})
        widened = verify_inter_shot_continuity(states, tolerance=0.25)
        widened_kinds = {item["kind"] for item in widened["boundaries"][0]["issues"]}
        self.assertEqual(widened_kinds, {"device_state"})

    def test_telemetry_end_state_reads_owner_device_and_pelvis(self) -> None:
        telemetry = {
            "frames": [
                {
                    "actors": {"linlan": {"pelvis": [0, 0, 0]}},
                    "props": {"sensor": {"owner": "chen", "device_state": "offline", "position": [1, 2, 3]}},
                },
                {
                    "actors": {"linlan": {"pelvis": [1.5, 0, 0.25]}},
                    "props": {"sensor": {"owner": "linlan", "device_state": "locked", "position": [2, 2, 3]}},
                },
            ]
        }
        start_actors, start_props, end_actors, end_props = end_states_from_telemetry(telemetry)
        self.assertEqual(start_props["sensor"]["owner"], "chen")
        self.assertEqual(end_props["sensor"]["device_state"], "locked")
        self.assertEqual(end_actors["linlan"]["position"], [1.5, 0.0, 0.25])
        self.assertEqual(start_actors["linlan"]["position"], [0.0, 0.0, 0.0])


class ConcatTests(unittest.TestCase):
    def test_concat_uses_imageio_ffmpeg(self) -> None:
        import imageio_ffmpeg

        called: dict[str, bool] = {}
        original = imageio_ffmpeg.get_ffmpeg_exe

        def wrapped() -> str:
            called["yes"] = True
            return original()

        imageio_ffmpeg.get_ffmpeg_exe = wrapped
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                first = root / "a.avi"
                second = root / "b.avi"
                output = root / "episode.mp4"
                first.write_bytes(b"a")
                second.write_bytes(b"b")
                seen: dict[str, list[str]] = {}

                def fake_run(command, **_kwargs):
                    seen["command"] = list(command)
                    Path(command[-1]).write_bytes(b"joined")
                    return subprocess.CompletedProcess(command, 0, "", "")

                concatenate_videos([first, second], output, run=fake_run)
        finally:
            imageio_ffmpeg.get_ffmpeg_exe = original
        self.assertTrue(called["yes"])
        self.assertEqual(seen["command"][0], original())
        self.assertEqual(seen["command"][5:7], ["-f", "concat"])


class BenchmarkMetricTests(unittest.TestCase):
    def test_metric_math(self) -> None:
        metrics = compute_profile_metrics({
            "total_frames": 240,
            "elapsed_sec": 12.0,
            "peak_memory_mb": 480.0,
            "cache_hits": 8,
            "cache_misses": 2,
            "failures": 1,
            "attempts": 4,
            "output_fps": 24,
        })
        self.assertEqual(metrics["fps"], 20.0)
        self.assertEqual(metrics["ms_per_frame"], 50.0)
        self.assertEqual(metrics["render_minutes_per_video_minute"], 1.2)
        self.assertEqual(metrics["cache_hit_rate"], 0.8)
        self.assertEqual(metrics["failure_rate"], 0.25)
        self.assertEqual(metrics["peak_memory_mb"], 480.0)
        self.assertEqual(metrics["video_seconds"], 10.0)
        unknown = compute_profile_metrics({"total_frames": 10, "elapsed_sec": 0.0})
        self.assertIsNone(unknown["fps"])
        self.assertIsNone(unknown["cache_hit_rate"])
        self.assertIsNone(unknown["failure_rate"])

    def test_api_spend_uses_ledger_and_budget_caps(self) -> None:
        moment = datetime(2026, 11, 28, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.json"
            budget = root / "budget.json"
            ledger.write_text(json.dumps({
                "version": 1,
                "entries": [
                    {
                        "status": "COMPLETED",
                        "final_micro_usd": 20_000,
                        "created_at": "2026-11-02T00:00:00+00:00",
                        "asset_id": "linlan",
                    },
                    {
                        "status": "COMPLETED",
                        "final_micro_usd": 0,
                        "cached": True,
                        "created_at": "2026-11-03T00:00:00+00:00",
                        "asset_id": "linlan",
                    },
                    {
                        "status": "FAILED",
                        "final_micro_usd": 9_000_000,
                        "created_at": "2026-11-04T00:00:00+00:00",
                    },
                    {
                        "status": "SUBMITTED",
                        "reserved_micro_usd": 5_000,
                        "created_at": "2026-11-05T00:00:00+00:00",
                    },
                    {
                        "status": "COMPLETED",
                        "final_micro_usd": 1_000_000,
                        "created_at": "2020-01-01T00:00:00+00:00",
                        "asset_id": "old",
                    },
                ],
            }), encoding="utf-8")
            budget.write_text(json.dumps({
                "max_usd_per_task": 5.0,
                "max_usd_per_month": 30.0,
                "paid_api_enabled": False,
                "fal_enabled": False,
                "halt_on_budget_exceeded": True,
            }), encoding="utf-8")
            spend = read_api_spend(ledger, budget, now=moment)
        self.assertAlmostEqual(spend["completed_spend_usd"], 1.02)
        self.assertAlmostEqual(spend["month_spend_usd"], 0.025)
        self.assertAlmostEqual(spend["reserved_usd"], 0.005)
        self.assertEqual(spend["cache_hit_count"], 1)
        self.assertAlmostEqual(spend["ledger_cache_hit_rate"], 1 / 3)
        self.assertTrue(spend["within_month_cap"])
        self.assertTrue(spend["within_task_cap"])
        self.assertFalse(spend["paid_api_enabled"])
        self.assertFalse(spend["halt_recommended"])
        self.assertEqual(spend["failed_count"], 1)

    def test_real_budget_file_is_readable(self) -> None:
        spend = read_api_spend(ROOT / "media" / "assets3d" / "ledger.json", ROOT / "configs" / "budget.json")
        self.assertGreater(spend["max_usd_per_month"], 0)
        self.assertGreaterEqual(spend["max_usd_per_month"], spend["max_usd_per_task"])
        self.assertIsInstance(spend["paid_api_enabled"], bool)
        self.assertGreaterEqual(spend["completed_spend_usd"], 0)
        self.assertTrue(spend["ledger_found"])

    def test_lavapipe_probe_is_honest(self) -> None:
        missing = probe_lavapipe(vulkaninfo_text="", icd_paths=[], search_environment=False)
        self.assertFalse(missing["lavapipe"]["available"])
        self.assertTrue(missing["lavapipe"]["skipped"])
        self.assertFalse(missing["vulkan_mobile"]["available"])
        self.assertTrue(missing["vulkan_mobile"]["skipped"])
        found = probe_lavapipe(
            vulkaninfo_text="GPU0: llvmpipe (LLVM 15.0.0) Lavapipe",
            icd_paths=[],
            search_environment=False,
        )
        self.assertTrue(found["lavapipe"]["available"])
        self.assertFalse(found["lavapipe"]["skipped"])
        self.assertTrue(found["vulkan_mobile"]["skipped"])
        live = probe_lavapipe()
        self.assertNotEqual(live["lavapipe"]["available"], live["lavapipe"]["skipped"])
        self.assertTrue(live["lavapipe"]["reason"])
        self.assertTrue(live["vulkan_mobile"]["skipped"])
        self.assertFalse(live["vulkan_mobile"]["available"])

    def test_dry_run_writes_json_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.json"
            budget = root / "budget.json"
            out_dir = root / "reports"
            ledger.write_text(json.dumps({
                "entries": [{
                    "status": "COMPLETED",
                    "final_micro_usd": 20_000,
                    "created_at": "2026-11-01T00:00:00+00:00",
                }]
            }), encoding="utf-8")
            budget.write_text((ROOT / "configs" / "budget.json").read_text(encoding="utf-8"), encoding="utf-8")
            code = benchmark_mod.main([
                "--dry-run",
                "--out-dir",
                str(out_dir),
                "--ledger",
                str(ledger),
                "--budget",
                str(budget),
                "--width",
                "1280",
                "--height",
                "720",
            ])
            self.assertEqual(code, 0)
            report = json.loads((out_dir / "benchmark_report.json").read_text(encoding="utf-8"))
            markdown = (out_dir / "BENCHMARK_REPORT.md").read_text(encoding="utf-8")
        self.assertEqual(report["mode"], "synthetic")
        self.assertFalse(report["godot_launched"])
        self.assertTrue(report["same_godot_binary"])
        self.assertTrue(report["same_resolution"])
        self.assertEqual(report["resolution"], {"width": 1280, "height": 720})
        baseline = report["baseline"]
        self.assertEqual(baseline["fps"], baseline["total_frames"] / baseline["elapsed_sec"])
        self.assertEqual(baseline["ms_per_frame"], baseline["elapsed_sec"] * 1000.0 / baseline["total_frames"])
        self.assertEqual(
            baseline["render_minutes_per_video_minute"],
            baseline["elapsed_sec"] / (baseline["total_frames"] / baseline["output_fps"]),
        )
        self.assertEqual(baseline["cache_hit_rate"], 0.8)
        self.assertEqual(baseline["failure_rate"], 0.0)
        self.assertAlmostEqual(report["api_spend"]["completed_spend_usd"], 0.02)
        self.assertIn("Baseline", markdown)
        self.assertIn("Cinematic", markdown)
        self.assertIn("Lavapipe", markdown)
        self.assertIn("API spend", markdown)
        self.assertTrue("skipped" in markdown.lower() or "available" in markdown.lower())
        built = build_benchmark_report(
            baseline={"total_frames": 24, "elapsed_sec": 2.0, "output_fps": 24, "peak_memory_mb": 10},
            cinematic={"total_frames": 24, "elapsed_sec": 4.0, "output_fps": 24, "peak_memory_mb": 12},
            api_spend=report["api_spend"],
            probe=report["software_renderer"],
            godot_bin=None,
            width=1280,
            height=720,
            mode="synthetic",
            godot_launched=False,
        )
        self.assertEqual(built["comparison"]["elapsed_ratio_cinematic_over_baseline"], 2.0)
        with tempfile.TemporaryDirectory() as tmp:
            json_path, md_path = write_benchmark_outputs(built, Path(tmp))
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())


class SchedulerCliTests(unittest.TestCase):
    def test_dry_run_writes_tasks_without_godot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "render_plan.json"
            out_dir = root / "out"
            stage.write_text(json.dumps(_plan("HIGH", 24, [1.0, 1.0], seed=5)), encoding="utf-8")
            code = scheduler_mod.main([
                "--stage",
                str(stage),
                "--out-dir",
                str(out_dir),
                "--workers",
                "4",
                "--dry-run",
            ])
            self.assertEqual(code, 0)
            payload = json.loads((out_dir / "render_tasks.json").read_text(encoding="utf-8"))
            self.assertEqual([shot["task_id"] for shot in payload["shots"]], ["shot_001", "shot_002"])
            self.assertEqual(payload["shots"][0]["end_frame"], 24)
            self.assertEqual(payload["shots"][1]["start_frame"], 24)
            self.assertEqual(payload["shots"][0]["tier"], "HIGH")
            self.assertFalse((out_dir / "render_state.json").exists())


if __name__ == "__main__":
    unittest.main()
