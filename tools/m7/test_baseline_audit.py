"""Regression tests for the M7 frozen-baseline audit."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline_audit as audit  # noqa: E402


class BaselineAuditMetricTests(unittest.TestCase):
    def test_dhash_duplicate_detection(self) -> None:
        gradient = np.tile(np.arange(0, 256, 16, dtype=np.uint8), (16, 1))
        rgb = np.dstack([gradient, gradient, gradient])
        copy = rgb.copy()
        reversed_rgb = rgb[:, ::-1].copy()

        self.assertEqual(audit.dhash(rgb), audit.dhash(copy))
        self.assertEqual(audit.hamming_distance(audit.dhash(rgb), audit.dhash(copy)), 0)
        self.assertGreater(
            audit.hamming_distance(audit.dhash(rgb), audit.dhash(reversed_rgb)), 0
        )

        records = []
        for sample_id, image in (("a", rgb), ("b", copy), ("c", reversed_rgb)):
            records.append({"sample_id": sample_id, **audit.perceptual_hashes(image)})
        pairs, total = audit.detect_duplicate_pairs(
            records, dhash_threshold=0, ahash_threshold=0
        )
        self.assertEqual(total, 1)
        self.assertEqual({pairs[0]["left"], pairs[0]["right"]}, {"a", "b"})
        self.assertTrue(pairs[0]["exact_hash_match"])

    def test_exposure_metrics(self) -> None:
        black = np.zeros((20, 20, 3), dtype=np.uint8)
        white = np.full((20, 20, 3), 255, dtype=np.uint8)
        red = np.zeros((20, 20, 3), dtype=np.uint8)
        red[..., 0] = 255

        black_metrics = audit.compute_exposure_metrics(black)
        white_metrics = audit.exposure_metrics(white)
        red_metrics = audit.compute_exposure_metrics(red)

        self.assertEqual(black_metrics["mean_luma"], 0.0)
        self.assertEqual(black_metrics["crushed_black_pct"], 100.0)
        self.assertEqual(white_metrics["mean_luma"], 255.0)
        self.assertEqual(white_metrics["blown_highlight_pct"], 100.0)
        self.assertAlmostEqual(red_metrics["mean_luma"], 54.213, places=3)
        self.assertEqual(red_metrics["saturation_mean"], 1.0)

    def test_shot_duration_statistics(self) -> None:
        stats = audit.shot_duration_stats([1.0, 2.0, 3.0, 10.0])
        self.assertEqual(stats["count"], 4)
        self.assertEqual(stats["min_s"], 1.0)
        self.assertEqual(stats["max_s"], 10.0)
        self.assertEqual(stats["mean_s"], 4.0)
        self.assertEqual(stats["median_s"], 2.5)
        self.assertEqual(stats["total_s"], 16.0)
        self.assertEqual(sum(item["count"] for item in stats["histogram"]), 4)


class BaselineAuditCliTests(unittest.TestCase):
    @staticmethod
    def _write_video(path: Path, frames: int, fps: float, act_index: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(
            str(path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (96, 54),
        )
        if not writer.isOpened():
            raise RuntimeError("OpenCV mp4v writer is unavailable")
        try:
            for frame in range(frames):
                image = np.zeros((54, 96, 3), dtype=np.uint8)
                image[:] = (
                    20 + act_index * 15,
                    35 + frame * 3,
                    55 + act_index * 20,
                )
                cv2.rectangle(
                    image,
                    (8 + frame, 9),
                    (42 + frame, 43),
                    (160, 175, 210),
                    -1,
                )
                writer.write(image)
        finally:
            writer.release()

    @classmethod
    def _make_synthetic_baseline(
        cls, root: Path
    ) -> tuple[Path, Path, Path]:
        baseline = root / "baseline"
        worker = root / "SoundBookWorker"
        cf_root = root / "SoundBookCF"
        (worker / "renderer").mkdir(parents=True)
        (worker / "renderer" / "cinematic_director.py").write_text(
            "def plan():\n    return True\n", encoding="utf-8"
        )
        (worker / "godot3d" / "player").mkdir(parents=True)
        (worker / "godot3d" / "player" / "main.gd").write_text(
            "func _ready():\n\tpass\n", encoding="utf-8"
        )
        (cf_root / "studio_app" / "src" / "soundstorywriter" / "media" / "cinematic").mkdir(
            parents=True
        )
        (
            cf_root
            / "studio_app"
            / "src"
            / "soundstorywriter"
            / "media"
            / "cinematic"
            / "composer.py"
        ).write_text("def compose():\n    return None\n", encoding="utf-8")

        pipeline = {
            "production_core": "synthetic",
            "acts": [{"act": act} for act in audit.ACTS],
        }
        baseline.mkdir(parents=True)
        (baseline / "pipeline_report.json").write_text(
            json.dumps(pipeline), encoding="utf-8"
        )
        (baseline / "concat.txt").write_text(
            "".join(f"file '{act}/{act}.mp4'\n" for act in audit.ACTS),
            encoding="utf-8",
        )

        fps = 10
        total_frames = 12
        episode_frames: list[np.ndarray] = []
        for act_index, act in enumerate(audit.ACTS):
            act_dir = baseline / act
            act_dir.mkdir()
            stage = {
                "fps": fps,
                "total_frames": total_frames,
                "actors": {
                    "hero": {
                        "model": "hero.glb",
                        "capabilities": {"tier": "TIER_A", "has_fingers": True},
                    }
                },
                "props": {"console": {"model": "console.glb"}},
                "shots": [
                    {
                        "id": "wide",
                        "beat_id": "wide",
                        "from": 0,
                        "frames": 6,
                        "shot_type": "wide",
                        "primary_subject": "hero",
                        "focus_target": "hero",
                        "description": "synthetic room wide",
                    },
                    {
                        "id": "console_close",
                        "beat_id": "console",
                        "from": 6,
                        "frames": 6,
                        "shot_type": "close_up",
                        "shot_intent": "prop_mech_closeup",
                        "primary_subject": "hero",
                        "focus_target": "hero",
                        "description": "hero at console",
                    },
                ],
            }
            stage_result = {
                "completed": True,
                "fps": fps,
                "total_frames": total_frames,
                "presented_frames": total_frames,
                "elapsed_sec": 0.4 + act_index * 0.1,
                "render_fps": total_frames / (0.4 + act_index * 0.1),
                "loaded_actors": 1,
                "props_loaded": 1,
                "props_failed": 0,
                "rover_loaded": False,
                "rover_wheels": 0,
                "handoffs": [
                    {
                        "frame": 9,
                        "from": "hero",
                        "to": "hero",
                        "prop_id": "console",
                        "hand_gap_m": 0.05,
                    }
                ],
            }
            is_fail = act in {"act2_medlab", "act4_bay"}
            qc_report = {
                "version": 1,
                "status": "FAIL" if is_fail else "PASS",
                "timeline": {
                    "fps": fps,
                    "total_frames": total_frames,
                    "duration_s": total_frames / fps,
                },
                "checks": [
                    {
                        "id": "prop_contact",
                        "name": "Prop hand contact",
                        "status": "FAIL" if is_fail else "PASS",
                        "frames": [9] if is_fail else [],
                        "issues": (
                            [
                                {
                                    "severity": "FAIL",
                                    "frame": 9,
                                    "subject": "console",
                                    "message": "prop hand gap 0.200 m exceeds 0.120 m",
                                }
                            ]
                            if is_fail
                            else []
                        ),
                        "replan_hints": ["smooth_prop_handoff"] if is_fail else [],
                    }
                ],
                "summary": {
                    "pass": 0 if is_fail else 1,
                    "warn": 0,
                    "fail": 1 if is_fail else 0,
                },
                "replan_suggestions": ["smooth_prop_handoff"] if is_fail else [],
            }
            telemetry_rows = []
            for frame in range(total_frames):
                if frame <= 5:
                    bbox = {
                        "min_x": -0.12,
                        "max_x": 0.12,
                        "min_y": -0.25,
                        "max_y": 0.25,
                        "in_frame": True,
                    }
                    clip = "walk" if 2 <= frame <= 4 else "idle"
                    shot_id, shot_type = "wide", "wide"
                else:
                    bbox = {
                        "min_x": -0.5,
                        "max_x": 0.5,
                        "min_y": -0.9,
                        "max_y": 1.2 if frame == 10 else 0.9,
                        "in_frame": True,
                    }
                    clip = "Mocap_Turn_Around" if 6 <= frame <= 8 else "idle"
                    shot_id, shot_type = "console_close", "close_up"
                telemetry_rows.append(
                    {
                        "frame": frame,
                        "actors": {
                            "hero": {
                                "actor_id": "hero",
                                "active_clip_name": clip,
                                "anim_state": clip,
                                "loco_state": clip,
                                "bbox_ndc": bbox,
                            }
                        },
                        "camera": {
                            "subject": {
                                "id": "hero",
                                "ndc_x": 0.0,
                                "ndc_y": 0.0,
                                "occluded": False,
                            },
                            "dynamic_occlusion_ratio": 0.0,
                        },
                        "props": {
                            "console": {
                                "state": "handoff" if 8 <= frame <= 10 else "held",
                                "interaction_phase": (
                                    "transfer_contact" if 8 <= frame <= 10 else ""
                                ),
                            }
                        },
                        "shot_id": shot_id,
                        "shot_type": shot_type,
                        "interaction_framing": {
                            "frame": frame,
                            "head_cropped": frame == 10,
                            "prop_occluded": False,
                        },
                    }
                )
            telemetry = {"fps": fps, "frames": telemetry_rows}
            interaction = {
                "version": 1,
                "causal_chain_valid": True,
                "device_online": act == "act4_bay",
                "frames": [],
                "ownership_log": [],
                "sound_cues": [],
                "device_timeline": [],
                "head_cropped_frames": 1,
                "empty_doorway_dwell_frames": 0,
                "prop_occlusion_frames": 0,
                "one_shot_loop_violations": 0,
                "handoff_contact_error_m": 0.05,
                "handoff_contact_mean_m": 0.05,
                "handoff_contact_min_m": 0.05,
                "socket_insert_error_m": 0.0,
                "socket_insert_mean_m": 0.0,
                "socket_insert_min_m": 0.0,
                "invariant_violations": [],
                "chain_errors": [],
            }
            for filename, payload in (
                ("stage3d.json", stage),
                ("stage-result.json", stage_result),
                ("qc_report.json", qc_report),
                ("qc_telemetry.json", telemetry),
                ("interaction_audit.json", interaction),
            ):
                (act_dir / filename).write_text(
                    json.dumps(payload), encoding="utf-8"
                )
            video_path = act_dir / f"{act}.mp4"
            cls._write_video(video_path, total_frames, fps, act_index)

            capture = cv2.VideoCapture(str(video_path))
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                episode_frames.append(frame)
            capture.release()

        episode_path = baseline / "episode_demo.mp4"
        writer = cv2.VideoWriter(
            str(episode_path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (96, 54),
        )
        if not writer.isOpened():
            raise RuntimeError("OpenCV mp4v writer is unavailable")
        try:
            for frame in episode_frames:
                writer.write(frame)
        finally:
            writer.release()
        return baseline, worker, cf_root

    def test_cli_output_generation_on_synthetic_data(self) -> None:
        with tempfile.TemporaryDirectory(prefix="baseline-audit-test-") as temp:
            root = Path(temp)
            baseline, worker, cf_root = self._make_synthetic_baseline(root)
            output = root / "outputs"
            result = audit.main(
                [
                    "--baseline-dir",
                    str(baseline),
                    "--output-dir",
                    str(output),
                    "--worker-root",
                    str(worker),
                    "--cf-root",
                    str(cf_root),
                    "--max-motion-strips",
                    "12",
                ]
            )
            self.assertEqual(result, 0)
            for filename in audit.OUTPUT_NAMES.values():
                path = output / filename
                self.assertTrue(path.is_file(), path)
                self.assertGreater(path.stat().st_size, 0)

            metrics = json.loads(
                (output / audit.OUTPUT_NAMES["metrics"]).read_text(encoding="utf-8")
            )
            self.assertEqual(metrics["shot_duration"]["overall"]["count"], 8)
            self.assertEqual(metrics["existing_qc"]["status_counts"]["FAIL"], 2)
            self.assertTrue(
                metrics["existing_qc"]["joined_episode"]["failed_acts_joined"]
            )
            self.assertGreater(
                metrics["motion_strips"]["detected_window_count"], 0
            )
            with Image.open(output / audit.OUTPUT_NAMES["contact"]) as image:
                image.verify()

    def test_real_generated_artifacts_are_valid(self) -> None:
        output = audit.DEFAULT_OUTPUT
        expected = [output / filename for filename in audit.OUTPUT_NAMES.values()]
        for path in expected:
            self.assertTrue(path.is_file(), f"missing generated artifact: {path}")
            self.assertGreater(path.stat().st_size, 100, path)

        metrics = json.loads(
            (output / audit.OUTPUT_NAMES["metrics"]).read_text(encoding="utf-8")
        )
        self.assertEqual(metrics["schema_version"], 1)
        self.assertEqual(metrics["baseline"]["acts"], list(audit.ACTS))
        self.assertEqual(metrics["baseline"]["parsed_json_file_count"], 21)
        self.assertGreater(metrics["shot_duration"]["overall"]["count"], 0)
        self.assertEqual(set(metrics["existing_qc"]["by_act"]), set(audit.ACTS))
        self.assertEqual(
            metrics["existing_qc"]["by_act"]["act2_medlab"]["status"], "FAIL"
        )
        self.assertEqual(
            metrics["existing_qc"]["by_act"]["act4_bay"]["status"], "FAIL"
        )

        with Image.open(output / audit.OUTPUT_NAMES["contact"]) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertGreater(image.width, 1000)
            self.assertGreater(image.height, 1000)
            image.verify()

        audit_text = (output / audit.OUTPUT_NAMES["audit"]).read_text(
            encoding="utf-8"
        )
        migration_text = (output / audit.OUTPUT_NAMES["migration"]).read_text(
            encoding="utf-8"
        )
        self.assertIn("act2_medlab", audit_text)
        self.assertIn("act4_bay", audit_text)
        self.assertIn("REPLACE_UNDER_CINEMATIC", migration_text)
        self.assertIn("SoundBookCF", migration_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
