#!/usr/bin/env python3
"""M7.12 three-tier QC with targeted retry.

Tier 1 is technical QC from ``tools/qc_pipeline.py``.  A critical failure or a
license failure stops the shot.  Tier 2 is the eight-dimension artistic rubric
in ``vision_qc.py`` (pass at 85 or above, and no dimension under 60 percent).
It always receives rendered frame paths for the shot, extracting samples with
``imageio_ffmpeg`` from the shot movie when those stills are not on disk.
Tier 3 compares muted-frame observations with the ground-truth story beat.

A missing vision API key is ``UNAVAILABLE``: it is not a technical failure and
it is not recorded as a pass.  Defect tags repair one shot.  When
``max_retries`` is exhausted the result is ``FAILED``; a passing status is
never invented.
"""
from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping

from renderer.m7.director_ir import REPAIR_HANDLERS, EpisodeIR, ROOT
from tools.m7.vision_qc import (
    ARTISTIC_RUBRIC,
    compare_silent_narrative,
    score_artistic_review,
)
from tools.qc_pipeline import run_qc

BUDGET_PATH = ROOT / "configs" / "budget.json"

CHECK_TAGS = {
    "asset_license_gate": ("character_ugly",),
    "animation_completeness": ("character_ugly", "motion_fail"),
    "grounding": ("motion_fail",),
    "foot_slide": ("motion_fail",),
    "cinematic_stance_slide": ("motion_fail",),
    "freeze_frames": ("motion_fail",),
    "prop_contact": ("interaction_fail",),
    "cinematic_prop_contact": ("interaction_fail",),
    "cinematic_socket_insertion": ("interaction_fail",),
    "cinematic_interaction_causality": ("interaction_fail",),
    "camera_bounds": ("framing_fail",),
    "subject_framing": ("framing_fail",),
    "exposure": ("lighting_fail",),
    "audio_sync": ("narrative_fail",),
}
HINT_TAGS = {
    "snap_to_ground": "motion_fail",
    "adjust_walk_speed": "motion_fail",
    "reseat_prop_in_hand": "interaction_fail",
    "smooth_prop_handoff": "interaction_fail",
    "fix_prop_ownership": "interaction_fail",
    "shift_camera_inward": "framing_fail",
    "widen_shot": "framing_fail",
    "retimeline_audio": "narrative_fail",
    "adjust_exposure": "lighting_fail",
    "restore_required_clip": "motion_fail",
    "upgrade_character_for_closeup": "character_ugly",
    "repair_timeline_stall": "motion_fail",
    "refine_precision_contact": "interaction_fail",
    "realign_key_socket": "interaction_fail",
    "repair_interaction_causality": "interaction_fail",
    "replace_unlicensed_asset": "character_ugly",
}


def load_budget(path: Path | str = BUDGET_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def budget_block_reason(
    budget: Mapping[str, Any],
    *,
    task_spent: float = 0.0,
    month_spent: float = 0.0,
    paid_requested: bool = False,
) -> str:
    if paid_requested and not bool(budget.get("paid_api_enabled", False)):
        return "paid API is disabled in configs/budget.json"
    if paid_requested and not bool(budget.get("fal_enabled", False)):
        return "fal is disabled in configs/budget.json"
    if bool(budget.get("halt_on_budget_exceeded", True)):
        task_cap = float(budget.get("max_usd_per_task", 0.0))
        month_cap = float(budget.get("max_usd_per_month", 0.0))
        if float(task_spent) > task_cap:
            return f"task spend {task_spent} exceeds max_usd_per_task {task_cap}"
        if float(month_spent) > month_cap:
            return f"month spend {month_spent} exceeds max_usd_per_month {month_cap}"
    return ""


def tags_for_check(check: Mapping[str, Any]) -> list[str]:
    tags: list[str] = []
    for tag in CHECK_TAGS.get(str(check.get("id") or ""), ()):
        if tag not in tags:
            tags.append(tag)
    for hint in check.get("replan_hints") or []:
        tag = HINT_TAGS.get(str(hint))
        if tag and tag not in tags:
            tags.append(tag)
    if str(check.get("status")) == "FAIL" and not tags:
        tags.append("narrative_fail")
    return tags


def narrative_ground_truth(beat: Mapping[str, Any]) -> dict[str, Any]:
    """Expose the story beat's prose under the keys silent-narrative QC reads."""
    truth = copy.deepcopy(dict(beat))
    change = beat.get("event_change") if isinstance(beat.get("event_change"), dict) else {}
    goal = beat.get("character_goal") if isinstance(beat.get("character_goal"), dict) else {}
    emotion = beat.get("emotional_shift") if isinstance(beat.get("emotional_shift"), dict) else {}
    props = beat.get("key_props") if isinstance(beat.get("key_props"), list) else []
    prop_text = " ".join(
        f"{item.get('prop_id', '')} {item.get('role', '')}".strip()
        for item in props
        if isinstance(item, dict)
    ).strip()
    truth["what_happened"] = str(change.get("summary") or "")
    truth["who_did_what"] = str(goal.get("goal") or "")
    truth["relationships"] = " ".join(
        part for part in (str(goal.get("character_id") or ""), str(emotion.get("character_id") or "")) if part
    )
    truth["key_prop"] = prop_text or str(change.get("summary") or "")
    truth["prop_transfer"] = prop_text or str(change.get("after") or "")
    truth["cause_of_change"] = f"{change.get('before', '')} {change.get('after', '')}".strip()
    truth["emotions"] = f"{emotion.get('from_emotion', '')} {emotion.get('to_emotion', '')}".strip()
    return truth


def _telemetry_rows(telemetry: Any) -> list[dict[str, Any]]:
    if isinstance(telemetry, list):
        raw = telemetry
    elif isinstance(telemetry, dict):
        raw = telemetry.get("frames", [])
    else:
        raw = []
    if isinstance(raw, dict):
        raw = list(raw.values())
    return [row for row in raw if isinstance(row, dict)]


_FRAME_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _nonempty(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _images_in(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return [
        item
        for item in sorted(directory.iterdir())
        if item.is_file() and item.suffix.lower() in _FRAME_SUFFIXES and _nonempty(item)
    ]


def _review_frames(path: Path | None) -> list[Path]:
    if path is None:
        return []
    return _images_in(Path(path))[:8]


def _matches_shot(path: Path, shot_id: str) -> bool:
    stem = path.stem.lower()
    key = shot_id.lower()
    return stem == key or stem.startswith(key + "_") or stem.startswith(key + "-")


def _is_shot_media(video: Path, shot_id: str) -> bool:
    key = shot_id.lower()
    return video.stem.lower() == key or video.parent.name.lower() == key


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _sample_times(start: float, duration: float, count: int = 3) -> list[float]:
    count = max(1, min(8, int(count)))
    span = duration if duration > 0 else 0.1
    if count == 1:
        return [max(0.0, start + span * 0.5)]
    return [max(0.0, start + span * ((index + 0.5) / count)) for index in range(count)]


def _missing_review(kind: str, expected: list[Path]) -> dict[str, Any]:
    label = "artistic QC has no frames" if kind == "artistic" else "narrative QC has no muted frames"
    shown = ", ".join(str(path) for path in expected) or "(no path)"
    return {
        "passed": False,
        "defect_tags": ["narrative_fail"],
        "status": "ERROR",
        "error": f"{label}; expected {shown}",
        "report": {"expected_paths": [str(path) for path in expected]},
    }


def _wrap_vision_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """Keep a missing vision key as UNAVAILABLE without inventing a pass."""
    status = result.get("status")
    if status == "UNAVAILABLE":
        message = str(result.get("error") or result.get("critique") or "vision QC unavailable")
        return {
            "passed": False,
            "defect_tags": [],
            "status": "UNAVAILABLE",
            "error": message,
            "report": dict(result),
        }
    tags = _dedupe(list(result.get("defect_tags") or []))
    if status == "ERROR" and not tags:
        tags = ["narrative_fail"]
    passed = bool(result.get("passed")) and status == "PASS"
    wrapped: dict[str, Any] = {
        "passed": passed,
        "defect_tags": tags,
        "status": status,
        "report": dict(result),
    }
    if status == "ERROR":
        wrapped["error"] = str(result.get("error") or result.get("critique") or "vision QC failed")
    return wrapped


def _review_unavailable(raw: Mapping[str, Any]) -> bool:
    if str(raw.get("status") or "") == "UNAVAILABLE":
        return True
    tiers = raw.get("tiers") or {}
    if not isinstance(tiers, dict):
        return False
    for name in ("artistic", "narrative"):
        tier = tiers.get(name)
        if isinstance(tier, dict) and tier.get("status") == "UNAVAILABLE":
            return True
    return False


def _dedupe(tags: list[str]) -> list[str]:
    result: list[str] = []
    for tag in tags:
        if tag in REPAIR_HANDLERS and tag not in result:
            result.append(tag)
    return result


class Orchestrator:
    """Run three QC tiers and repair only the shot that failed."""

    def __init__(
        self,
        *,
        max_retries: int = 3,
        budget_path: Path | str = BUDGET_PATH,
        task_spent: float = 0.0,
        month_spent: float = 0.0,
        paid_requested: bool = False,
        technical_reports: Mapping[str, Mapping[str, Any]] | None = None,
        artistic_scores: Mapping[str, Mapping[str, Any]] | None = None,
        narrative_observations: Mapping[str, Mapping[str, Any]] | None = None,
        frames_for_shot: Mapping[str, list[Any]] | None = None,
    ) -> None:
        self.max_retries = max(0, int(max_retries))
        self.budget = load_budget(budget_path)
        self.task_spent = float(task_spent)
        self.month_spent = float(month_spent)
        self.paid_requested = bool(paid_requested)
        self.technical_reports = dict(technical_reports or {})
        self.artistic_scores = dict(artistic_scores or {})
        self.narrative_observations = dict(narrative_observations or {})
        self.frames_for_shot = dict(frames_for_shot or {})
        self.artistic_calls = 0
        self.narrative_calls = 0
        self._qc_cache: dict[int, dict[str, Any]] = {}
        self.review_dir: Path | None = None
        self._episode: EpisodeIR | None = None
        self._video_path: Path | None = None
        self._resolved_frames: dict[str, list[Path]] = {}

    def budget_reason(self) -> str:
        return budget_block_reason(
            self.budget,
            task_spent=self.task_spent,
            month_spent=self.month_spent,
            paid_requested=self.paid_requested,
        )

    def tier_technical(
        self,
        shot_id: str,
        stage: Mapping[str, Any] | None = None,
        telemetry: Any = None,
        *,
        video_path: Path | str | None = None,
        review_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        if shot_id in self.technical_reports:
            report = copy.deepcopy(dict(self.technical_reports[shot_id]))
        elif stage is not None and telemetry is not None:
            report = run_qc(
                dict(stage),
                telemetry,
                video_path=video_path,
                review_dir=review_dir,
                cinematic_thresholds=str((stage or {}).get("production_profile") or "").lower() == "cinematic",
            )
        else:
            return {
                "passed": False,
                "hard_block": True,
                "license_failure": False,
                "defect_tags": ["motion_fail"],
                "status": "ERROR",
                "error": "technical QC has no telemetry",
                "report": {},
            }
        return self._summarize_technical(report)

    def _summarize_technical(self, report: Mapping[str, Any]) -> dict[str, Any]:
        checks = [check for check in report.get("checks") or [] if isinstance(check, dict)]
        failures = [check for check in checks if check.get("status") == "FAIL"]
        license_failure = any(
            check.get("id") == "asset_license_gate" and check.get("status") == "FAIL" for check in checks
        )
        tags: list[str] = []
        for check in failures:
            for tag in tags_for_check(check):
                if tag not in tags:
                    tags.append(tag)
        if license_failure and "character_ugly" not in tags:
            tags.insert(0, "character_ugly")
        hard_block = bool(failures) or license_failure
        return {
            "passed": not hard_block,
            "hard_block": hard_block,
            "license_failure": license_failure,
            "defect_tags": _dedupe(tags),
            "status": "FAIL" if hard_block else "PASS",
            "report": dict(report),
        }

    def technical_from_report(self, episode: EpisodeIR, shot_id: str, report: Mapping[str, Any]) -> dict[str, Any]:
        """Keep a full-episode QC failure on the shot that owns its frames.

        A failure with no frame list, including the license gate, applies to every shot.
        """
        start, end = episode.frame_range(shot_id)
        relevant: list[dict[str, Any]] = []
        for check in report.get("checks") or []:
            if not isinstance(check, dict) or check.get("status") != "FAIL":
                continue
            frames = [
                int(frame)
                for frame in check.get("frames") or []
                if isinstance(frame, int) and not isinstance(frame, bool)
            ]
            if frames and not any(start <= frame < end for frame in frames):
                continue
            scoped = dict(check)
            if frames:
                scoped["frames"] = [frame for frame in frames if start <= frame < end]
            relevant.append(scoped)
        status = "FAIL" if relevant else "PASS"
        return self._summarize_technical({"status": status, "checks": relevant})

    def _technical_for_shot(
        self,
        episode: EpisodeIR,
        shot_id: str,
        *,
        telemetry: Any,
        video_path: Path | str | None,
        review_dir: Path | str | None,
    ) -> dict[str, Any]:
        if shot_id in self.technical_reports or telemetry is None:
            return self.tier_technical(shot_id)
        rows = _telemetry_rows(telemetry)
        start, end = episode.frame_range(shot_id)
        shot_frames = max(1, end - start)
        max_frame = max((int(row.get("frame") or 0) for row in rows), default=0)
        total = int(episode.primary_stage().get("total_frames") or 0)
        local = total > shot_frames + 2 and max_frame + 1 <= shot_frames + 2
        if local:
            report = run_qc(
                episode.single_shot_stage(shot_id),
                telemetry,
                video_path=None,
                cinematic_thresholds=True,
            )
            return self._summarize_technical(report)
        key = id(telemetry)
        if key not in self._qc_cache:
            self._qc_cache[key] = run_qc(
                episode.primary_stage(),
                telemetry,
                video_path=video_path,
                review_dir=review_dir,
                cinematic_thresholds=True,
            )
        return self.technical_from_report(episode, shot_id, self._qc_cache[key])

    def _remember_frames(self, shot_id: str, frames: list[Path]) -> list[Path]:
        stored = list(frames[:8])
        self._resolved_frames[shot_id] = stored
        return stored

    def _media_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self.review_dir is not None:
            roots.append(Path(self.review_dir).parent)
        if self._video_path is not None:
            roots.append(Path(self._video_path).parent)
        return _dedupe_paths(roots)

    def _supplied_frames(self, shot_id: str) -> list[Path]:
        frames: list[Path] = []
        for item in self.frames_for_shot.get(shot_id) or []:
            path = Path(item)
            if path.suffix.lower() in _FRAME_SUFFIXES and _nonempty(path):
                frames.append(path)
        return frames[:8]

    def _best_stills(self, shot_id: str) -> list[Path]:
        groups: list[list[Path]] = []
        if self.review_dir is not None:
            groups.append(_images_in(Path(self.review_dir) / shot_id))
        if self._video_path is not None:
            groups.append(_images_in(Path(self._video_path).parent / "review" / shot_id))
        named_roots: list[Path] = []
        if self.review_dir is not None:
            review = Path(self.review_dir)
            named_roots.extend([review.parent / "frames", review])
        if self._video_path is not None:
            named_roots.append(Path(self._video_path).parent / "frames")
        named: list[Path] = []
        seen: set[str] = set()
        for root in named_roots:
            for image in _images_in(root):
                if not _matches_shot(image, shot_id):
                    continue
                key = str(image)
                if key in seen:
                    continue
                seen.add(key)
                named.append(image)
        groups.append(named[:8])
        for group in groups:
            if group:
                return group[:8]
        return []

    def _shot_specific_videos(self, shot_id: str) -> list[Path]:
        relatives = [
            Path("shots") / shot_id / f"{shot_id}.mp4",
            Path(f"{shot_id}.mp4"),
            Path("shots") / shot_id / "shot.mp4",
            Path("retries") / shot_id / f"{shot_id}.mp4",
            Path("retries") / shot_id / "silent.mp4",
            Path("shots") / shot_id / "silent.mp4",
            Path("retries") / shot_id / "silent.avi",
            Path("shots") / shot_id / "silent.avi",
        ]
        found: list[Path] = []
        seen: set[str] = set()
        for root in self._media_roots():
            for relative in relatives:
                candidate = root / relative
                if not _nonempty(candidate):
                    continue
                try:
                    key = str(candidate.resolve())
                except OSError:
                    key = str(candidate)
                if key in seen:
                    continue
                seen.add(key)
                found.append(candidate)
        if self._video_path is not None and _is_shot_media(self._video_path, shot_id) and _nonempty(self._video_path):
            try:
                key = str(self._video_path.resolve())
            except OSError:
                key = str(self._video_path)
            if key not in seen:
                found.insert(0, self._video_path)
        return found

    def _video_candidates(self, shot_id: str) -> list[Path]:
        found = list(self._shot_specific_videos(shot_id))
        seen: set[str] = set()
        for path in found:
            try:
                seen.add(str(path.resolve()))
            except OSError:
                seen.add(str(path))
        if self._video_path is not None and _nonempty(self._video_path):
            try:
                key = str(self._video_path.resolve())
            except OSError:
                key = str(self._video_path)
            if key not in seen:
                found.append(self._video_path)
        return found

    def _newer_shot_video(self, shot_id: str, stills: list[Path]) -> Path | None:
        videos = self._shot_specific_videos(shot_id)
        if not videos or not stills:
            return None
        try:
            still_mtime = max(path.stat().st_mtime for path in stills)
        except OSError:
            return videos[0]
        for video in videos:
            try:
                if video.stat().st_mtime > still_mtime + 1e-3:
                    return video
            except OSError:
                continue
        return None

    def _window_seconds(self, shot_id: str, video: Path) -> tuple[float, float]:
        start_frame = 0
        fps = 24
        duration = 3.0
        episode = self._episode
        if episode is not None:
            try:
                start_frame, end_frame = episode.frame_range(shot_id)
                fps = max(int(episode.fps), 1)
                duration = max(end_frame - start_frame, 1) / float(fps)
            except (AttributeError, KeyError, StopIteration, TypeError, ValueError):
                start_frame = 0
                fps = 24
                duration = 3.0
        if _is_shot_media(video, shot_id):
            return 0.0, duration
        return start_frame / float(fps), duration

    def _extract_dir(self, shot_id: str) -> Path:
        if self.review_dir is not None:
            return Path(self.review_dir) / shot_id
        if self._video_path is not None:
            return self._video_path.parent / "review" / shot_id
        return Path("review") / shot_id

    def _extract_frames(self, shot_id: str, video: Path) -> list[Path]:
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError, OSError, AttributeError, RuntimeError):
            return []
        if not ffmpeg or not _nonempty(video):
            return []
        destination = self._extract_dir(shot_id)
        destination.mkdir(parents=True, exist_ok=True)
        start, duration = self._window_seconds(shot_id, video)
        written: list[Path] = []
        for index, time_s in enumerate(_sample_times(start, duration)):
            target = destination / f"frame_{index:02d}.jpg"
            try:
                completed = subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-ss",
                        f"{time_s:.3f}",
                        "-i",
                        str(video),
                        "-frames:v",
                        "1",
                        str(target),
                    ],
                    check=False,
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=120,
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if completed.returncode == 0 and _nonempty(target):
                written.append(target)
        return written[:8]

    def _expected_paths(self, shot_id: str) -> list[Path]:
        if shot_id in self.frames_for_shot:
            supplied = [Path(item) for item in self.frames_for_shot.get(shot_id) or []]
            return supplied or [Path("frames") / f"{shot_id}.png"]
        paths: list[Path] = []
        if self.review_dir is not None:
            review = Path(self.review_dir)
            paths.append(review / f"{shot_id}.png")
            paths.append(review.parent / "frames" / f"{shot_id}.jpg")
        if self._video_path is not None:
            video = Path(self._video_path)
            paths.append(video.parent / "frames" / f"{shot_id}.jpg")
            paths.append(video.parent / f"{shot_id}.mp4")
            paths.append(video)
        elif self.review_dir is not None:
            paths.append(Path(self.review_dir).parent / f"{shot_id}.mp4")
        return _dedupe_paths(paths) or [Path("frames") / f"{shot_id}.png"]

    def _resolve_frames(self, shot_id: str) -> list[Path]:
        """Return rendered stills, or frames extracted from the shot movie."""
        if shot_id in self._resolved_frames:
            return list(self._resolved_frames[shot_id])
        if shot_id in self.frames_for_shot:
            return self._remember_frames(shot_id, self._supplied_frames(shot_id))
        stills = self._best_stills(shot_id)
        newer = self._newer_shot_video(shot_id, stills)
        if newer is not None:
            extracted = self._extract_frames(shot_id, newer)
            if extracted:
                return self._remember_frames(shot_id, extracted)
        if stills:
            return self._remember_frames(shot_id, stills)
        generic = _review_frames(self.review_dir)
        if generic:
            return self._remember_frames(shot_id, generic)
        for video in self._video_candidates(shot_id):
            extracted = self._extract_frames(shot_id, video)
            if extracted:
                return self._remember_frames(shot_id, extracted)
        return self._remember_frames(shot_id, [])

    def tier_artistic(self, shot_id: str) -> dict[str, Any]:
        self.artistic_calls += 1
        if shot_id in self.artistic_scores:
            return _wrap_vision_result(score_artistic_review(dict(self.artistic_scores[shot_id])))
        frames = self._resolve_frames(shot_id)
        if not frames:
            return _missing_review("artistic", self._expected_paths(shot_id))
        from tools.m7.vision_qc import artistic_frame_review

        return _wrap_vision_result(artistic_frame_review(frames))

    def tier_narrative(self, episode: EpisodeIR, shot_id: str) -> dict[str, Any]:
        self.narrative_calls += 1
        plan = episode.shot_plan(shot_id)
        truth = narrative_ground_truth(episode.beat(plan["beat_id"]))
        if shot_id in self.narrative_observations:
            return _wrap_vision_result(compare_silent_narrative(dict(self.narrative_observations[shot_id]), truth))
        frames = self._resolve_frames(shot_id)
        if not frames:
            return _missing_review("narrative", self._expected_paths(shot_id))
        from tools.m7.vision_qc import silent_narrative_review

        return _wrap_vision_result(silent_narrative_review(frames, truth))

    def evaluate_tiers(
        self,
        episode: EpisodeIR,
        shot_id: str,
        *,
        telemetry: Any = None,
        video_path: Path | str | None = None,
        review_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        self._episode = episode
        self._video_path = None if video_path is None else Path(video_path)
        if review_dir is not None:
            self.review_dir = Path(review_dir)
        self._resolved_frames.pop(shot_id, None)
        technical = self._technical_for_shot(
            episode,
            shot_id,
            telemetry=telemetry,
            video_path=video_path,
            review_dir=review_dir,
        )
        if technical["hard_block"]:
            return {
                "passed": False,
                "defect_tags": technical["defect_tags"],
                "tiers": {
                    "technical": technical,
                    "artistic": {"skipped": "technical hard block"},
                    "narrative": {"skipped": "technical hard block"},
                },
            }
        artistic = self.tier_artistic(shot_id)
        if artistic.get("status") == "UNAVAILABLE":
            return {
                "passed": False,
                "status": "UNAVAILABLE",
                "defect_tags": [],
                "tiers": {
                    "technical": technical,
                    "artistic": artistic,
                    "narrative": {"skipped": "vision unavailable"},
                },
            }
        if not artistic["passed"]:
            return {
                "passed": False,
                "defect_tags": artistic["defect_tags"],
                "tiers": {
                    "technical": technical,
                    "artistic": artistic,
                    "narrative": {"skipped": "artistic gate"},
                },
            }
        narrative = self.tier_narrative(episode, shot_id)
        if narrative.get("status") == "UNAVAILABLE":
            return {
                "passed": False,
                "status": "UNAVAILABLE",
                "defect_tags": [],
                "tiers": {
                    "technical": technical,
                    "artistic": artistic,
                    "narrative": narrative,
                },
            }
        return {
            "passed": bool(narrative["passed"]),
            "defect_tags": narrative["defect_tags"],
            "tiers": {
                "technical": technical,
                "artistic": artistic,
                "narrative": narrative,
            },
        }

    def run(
        self,
        episode: EpisodeIR,
        *,
        evaluate: Callable[[str, int], Mapping[str, Any]] | None = None,
        render_shot: Callable[[str], None] | None = None,
        telemetry: Any = None,
        video_path: Path | str | None = None,
        review_dir: Path | str | None = None,
        shot_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        reason = self.budget_reason()
        if reason:
            report = {
                "status": "FAILED",
                "passed": False,
                "reason": "budget",
                "message": reason,
                "retries_exhausted": False,
                "shots": {},
            }
            return {
                "status": "FAILED",
                "passed": False,
                "max_retries": self.max_retries,
                "shots": {},
                "rendered_shots": [],
                "failure_report": report,
            }

        def default_evaluate(shot_id: str, _attempt: int) -> Mapping[str, Any]:
            return self.evaluate_tiers(
                episode,
                shot_id,
                telemetry=telemetry,
                video_path=video_path,
                review_dir=review_dir,
            )

        evaluator = evaluate or default_evaluate
        selected = list(shot_ids or episode.shot_ids())
        shot_reports: dict[str, Any] = {}
        rendered: list[str] = []
        for shot_id in selected:
            report = self._run_shot(episode, shot_id, evaluator, render_shot, rendered)
            shot_reports[shot_id] = report
        statuses = [shot_reports[shot_id]["status"] for shot_id in selected]
        if any(item not in {"PASS", "UNAVAILABLE"} for item in statuses):
            status = "FAILED"
        elif any(item == "UNAVAILABLE" for item in statuses):
            status = "UNAVAILABLE"
        else:
            status = "PASS"
        failure_report = None
        if status == "FAILED":
            failure_report = {
                "status": "FAILED",
                "passed": False,
                "message": "One or more shots failed after the allowed retries.",
                "shots": {
                    shot_id: shot_reports[shot_id].get("failure_report")
                    for shot_id, payload in shot_reports.items()
                    if payload["status"] != "PASS"
                },
            }
        elif status == "UNAVAILABLE":
            failure_report = {
                "status": "UNAVAILABLE",
                "passed": False,
                "reason": "vision",
                "message": "Vision QC is unavailable. Refusing to mark the episode as PASS.",
                "shots": {
                    shot_id: shot_reports[shot_id].get("failure_report")
                    for shot_id, payload in shot_reports.items()
                    if payload["status"] != "PASS"
                },
            }
        return {
            "status": status,
            "passed": status == "PASS",
            "max_retries": self.max_retries,
            "shots": shot_reports,
            "rendered_shots": rendered,
            "failure_report": failure_report,
        }

    def _run_shot(
        self,
        episode: EpisodeIR,
        shot_id: str,
        evaluate: Callable[[str, int], Mapping[str, Any]],
        render_shot: Callable[[str], None] | None,
        rendered: list[str],
    ) -> dict[str, Any]:
        attempts: list[dict[str, Any]] = []
        handlers: list[dict[str, Any]] = []
        for attempt in range(self.max_retries + 1):
            if attempt > 0:
                tags = list(attempts[-1].get("defect_tags") or [])
                for tag in tags:
                    if tag not in REPAIR_HANDLERS:
                        continue
                    handler = episode.repair(tag, shot_id, attempt)
                    handlers.append({"attempt": attempt, "tag": tag, "handler": handler})
                if render_shot is not None:
                    render_shot(shot_id)
                    rendered.append(shot_id)
            raw = dict(evaluate(shot_id, attempt))
            if _review_unavailable(raw):
                result = {
                    "passed": False,
                    "defect_tags": [],
                    "tiers": raw.get("tiers") or {},
                    "status": "UNAVAILABLE",
                }
                attempts.append(result)
                failure = {
                    "shot_id": shot_id,
                    "status": "UNAVAILABLE",
                    "passed": False,
                    "retries_exhausted": False,
                    "max_retries": self.max_retries,
                    "attempts": attempts,
                    "handlers": handlers,
                    "defect_tags": [],
                    "message": "Vision QC is unavailable. Refusing to mark this shot as PASS.",
                }
                return {
                    "status": "UNAVAILABLE",
                    "passed": False,
                    "shot_id": shot_id,
                    "attempts": attempt + 1,
                    "attempt_reports": attempts,
                    "handlers": handlers,
                    "retries_exhausted": False,
                    "failure_report": failure,
                }
            passed = bool(raw.get("passed"))
            result = {
                "passed": passed,
                "defect_tags": _dedupe([str(tag) for tag in raw.get("defect_tags") or []]),
                "tiers": raw.get("tiers") or {},
            }
            attempts.append(result)
            if passed:
                return {
                    "status": "PASS",
                    "passed": True,
                    "shot_id": shot_id,
                    "attempts": attempt + 1,
                    "attempt_reports": attempts,
                    "handlers": handlers,
                    "failure_report": None,
                }
        failure = {
            "shot_id": shot_id,
            "status": "FAILED",
            "passed": False,
            "retries_exhausted": True,
            "max_retries": self.max_retries,
            "attempts": attempts,
            "handlers": handlers,
            "defect_tags": attempts[-1].get("defect_tags") or [],
            "message": "Retries exhausted. Refusing to mark this shot as PASS.",
        }
        return {
            "status": "FAILED",
            "passed": False,
            "shot_id": shot_id,
            "attempts": self.max_retries + 1,
            "attempt_reports": attempts,
            "handlers": handlers,
            "retries_exhausted": True,
            "failure_report": failure,
        }


__all__ = [
    "CHECK_TAGS",
    "Orchestrator",
    "budget_block_reason",
    "load_budget",
    "narrative_ground_truth",
    "tags_for_check",
]
