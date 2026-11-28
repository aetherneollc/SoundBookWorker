"""Quantitative audit of the frozen M6 four-act 3D episode baseline.

The audit is intentionally read-only with respect to the renderer and the
baseline media.  It parses the authored stage, render result, QC telemetry,
QC report, and interaction audit for every act; samples video frames in
memory; and emits only the M7 baseline evidence artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    import imageio_ffmpeg
except ImportError:  # pragma: no cover - cv2 remains a supported backend
    imageio_ffmpeg = None


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = ROOT / "media" / "m6_3d" / "episode_demo"
DEFAULT_OUTPUT = ROOT / "outputs" / "baseline"
DEFAULT_CF_ROOT = ROOT.parent / "SoundBookCF"

ACTS = ("act1_corridor", "act2_medlab", "act3_command", "act4_bay")
REQUIRED_ACT_FILES = (
    "stage3d.json",
    "stage-result.json",
    "qc_report.json",
    "qc_telemetry.json",
    "interaction_audit.json",
)
OUTPUT_NAMES = {
    "metrics": "BASELINE_METRICS.json",
    "contact": "BASELINE_CONTACT_SHEET.jpg",
    "audit": "BASELINE_AUDIT.md",
    "migration": "MIGRATION_PLAN.md",
}

WIDE_TYPES = {"wide", "establishing", "master"}
CLOSE_TYPES = {"close_up", "extreme_close_up", "reaction", "closeup", "ecu"}
EQUIPMENT_WORDS = {
    "console",
    "equipment",
    "sensor",
    "module",
    "panel",
    "device",
    "screen",
    "array",
    "table",
    "prop",
    "mechan",
    "socket",
    "impact",
}
MOTION_WORDS = {
    "walking": ("walk", "jog", "sprint", "run", "locomotion"),
    "turning": ("turn", "pivot", "look_back", "snap_look"),
    "handoff": ("handoff", "transfer", "offer", "receive", "grab_pull"),
}
HISTOGRAM_BINS = (0.0, 1.0, 2.0, 3.0, 5.0, 8.0, math.inf)
HASH_HEX_WIDTH = 16


class AuditError(RuntimeError):
    """Raised when the frozen baseline is incomplete or unreadable."""


def _round(value: Any, digits: int = 4) -> Any:
    if isinstance(value, (np.floating, float)):
        value = float(value)
        if math.isfinite(value):
            return round(value, digits)
        return None
    return value


def _safe_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mean(values: Iterable[float]) -> float | None:
    clean = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return _round(statistics.fmean(clean)) if clean else None


def _format_seconds(value: float | None) -> str:
    if value is None:
        return "n/a"
    minutes, seconds = divmod(max(0.0, float(value)), 60.0)
    return f"{int(minutes):02d}:{seconds:05.2f}"


def resolve_ffmpeg() -> str | None:
    """Resolve ffmpeg from PATH, falling back to imageio-ffmpeg."""
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    if imageio_ffmpeg is not None:
        try:
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return None
    return None


def _as_pil(image: Image.Image | np.ndarray) -> Image.Image:
    if isinstance(image, Image.Image):
        return image.convert("RGB")
    array = np.asarray(image)
    if array.ndim == 2:
        return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), "L").convert("RGB")
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError("expected a grayscale or RGB image")
    return Image.fromarray(np.clip(array[..., :3], 0, 255).astype(np.uint8), "RGB")


def dhash(image: Image.Image | np.ndarray, hash_size: int = 8) -> int:
    """Return a difference hash as an integer."""
    if hash_size <= 0:
        raise ValueError("hash_size must be positive")
    gray = _as_pil(image).convert("L").resize(
        (hash_size + 1, hash_size), Image.Resampling.LANCZOS
    )
    pixels = np.asarray(gray, dtype=np.int16)
    bits = pixels[:, 1:] > pixels[:, :-1]
    value = 0
    for bit in bits.ravel():
        value = (value << 1) | int(bit)
    return value


def ahash(image: Image.Image | np.ndarray, hash_size: int = 8) -> int:
    """Return an average hash as an integer."""
    if hash_size <= 0:
        raise ValueError("hash_size must be positive")
    gray = _as_pil(image).convert("L").resize(
        (hash_size, hash_size), Image.Resampling.LANCZOS
    )
    pixels = np.asarray(gray, dtype=np.float32)
    bits = pixels >= float(pixels.mean())
    value = 0
    for bit in bits.ravel():
        value = (value << 1) | int(bit)
    return value


def hamming_distance(left: int, right: int) -> int:
    """Count differing bits between two integer hashes."""
    return int(int(left) ^ int(right)).bit_count()


def perceptual_hashes(image: Image.Image | np.ndarray) -> dict[str, Any]:
    """Compute both hashes used by duplicate detection."""
    d_value = dhash(image)
    a_value = ahash(image)
    return {
        "dhash": f"{d_value:0{HASH_HEX_WIDTH}x}",
        "ahash": f"{a_value:0{HASH_HEX_WIDTH}x}",
        "_dhash_int": d_value,
        "_ahash_int": a_value,
    }


def _hash_int(record: dict[str, Any], key: str) -> int:
    private = record.get(f"_{key}_int")
    if private is not None:
        return int(private)
    raw = record.get(key, 0)
    if isinstance(raw, str):
        return int(raw, 16)
    return int(raw)


def compute_exposure_metrics(image: Image.Image | np.ndarray) -> dict[str, float]:
    """Measure luma and saturation on an RGB image.

    Percentages are expressed on a 0..100 scale.  Saturation uses the HSV
    definition and is expressed on a 0..1 scale.
    """
    rgb = np.asarray(_as_pil(image), dtype=np.float32)
    luma = (
        0.2126 * rgb[..., 0]
        + 0.7152 * rgb[..., 1]
        + 0.0722 * rgb[..., 2]
    )
    high = rgb.max(axis=2)
    low = rgb.min(axis=2)
    saturation = np.zeros_like(high, dtype=np.float32)
    nonzero = high > 0.0
    saturation[nonzero] = (high[nonzero] - low[nonzero]) / high[nonzero]
    return {
        "mean_luma": _round(float(luma.mean())),
        "luma_std": _round(float(luma.std())),
        "blown_highlight_pct": _round(float(np.mean(luma > 245.0) * 100.0)),
        "crushed_black_pct": _round(float(np.mean(luma < 10.0) * 100.0)),
        "saturation_mean": _round(float(saturation.mean())),
        "saturation_std": _round(float(saturation.std())),
        "low_saturation_pct": _round(float(np.mean(saturation < 0.10) * 100.0)),
        "high_saturation_pct": _round(float(np.mean(saturation > 0.90) * 100.0)),
    }


# Public alias used by downstream tests/tools.
exposure_metrics = compute_exposure_metrics


def _histogram(durations: Sequence[float]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for lower, upper in zip(HISTOGRAM_BINS[:-1], HISTOGRAM_BINS[1:]):
        if math.isinf(upper):
            count = sum(1 for value in durations if value >= lower)
            label = f"{lower:g}+"
            upper_value: float | None = None
        else:
            count = sum(1 for value in durations if lower <= value < upper)
            label = f"{lower:g}-{upper:g}"
            upper_value = upper
        result.append(
            {
                "label_s": label,
                "lower_s": lower,
                "upper_s": upper_value,
                "count": count,
            }
        )
    return result


def shot_duration_stats(durations: Sequence[float]) -> dict[str, Any]:
    """Compute count/min/max/mean/median plus a fixed duration histogram."""
    clean = sorted(float(value) for value in durations if float(value) >= 0.0)
    if not clean:
        return {
            "count": 0,
            "min_s": None,
            "max_s": None,
            "mean_s": None,
            "median_s": None,
            "total_s": 0.0,
            "histogram": _histogram([]),
        }
    return {
        "count": len(clean),
        "min_s": _round(clean[0]),
        "max_s": _round(clean[-1]),
        "mean_s": _round(statistics.fmean(clean)),
        "median_s": _round(statistics.median(clean)),
        "total_s": _round(sum(clean)),
        "histogram": _histogram(clean),
    }


duration_statistics = shot_duration_stats


def _record_id(record: dict[str, Any]) -> str:
    return str(
        record.get("sample_id")
        or record.get("shot_key")
        or record.get("id")
        or record.get("shot_id")
        or "record"
    )


def detect_duplicate_pairs(
    records: Sequence[dict[str, Any]],
    *,
    dhash_threshold: int = 8,
    ahash_threshold: int = 10,
    cross_shot_only: bool = False,
    pair_limit: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Find near-duplicate record pairs using both dHash and aHash.

    Returns ``(reported_pairs, total_pair_count)`` so callers may cap verbose
    output without losing the quantitative total.
    """
    matches: list[dict[str, Any]] = []
    total = 0
    for left, right in itertools.combinations(records, 2):
        if cross_shot_only and left.get("shot_key") == right.get("shot_key"):
            continue
        d_distance = hamming_distance(_hash_int(left, "dhash"), _hash_int(right, "dhash"))
        a_distance = hamming_distance(_hash_int(left, "ahash"), _hash_int(right, "ahash"))
        if d_distance > dhash_threshold or a_distance > ahash_threshold:
            continue
        total += 1
        if pair_limit is None or len(matches) < pair_limit:
            matches.append(
                {
                    "left": _record_id(left),
                    "right": _record_id(right),
                    "left_shot": left.get("shot_key"),
                    "right_shot": right.get("shot_key"),
                    "dhash_distance": d_distance,
                    "ahash_distance": a_distance,
                    "exact_hash_match": d_distance == 0 and a_distance == 0,
                }
            )
    matches.sort(
        key=lambda item: (
            item["dhash_distance"] + item["ahash_distance"],
            item["left"],
            item["right"],
        )
    )
    return matches, total


def _duplicate_groups(pairs: Sequence[dict[str, Any]]) -> list[list[str]]:
    adjacency: dict[str, set[str]] = defaultdict(set)
    for pair in pairs:
        left, right = str(pair["left"]), str(pair["right"])
        adjacency[left].add(right)
        adjacency[right].add(left)
    groups: list[list[str]] = []
    seen: set[str] = set()
    for node in sorted(adjacency):
        if node in seen:
            continue
        stack = [node]
        component: list[str] = []
        seen.add(node)
        while stack:
            current = stack.pop()
            component.append(current)
            for neighbor in adjacency[current]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        if len(component) > 1:
            groups.append(sorted(component))
    groups.sort(key=lambda group: (-len(group), group))
    return groups


def _read_json(path: Path) -> tuple[Any, dict[str, Any]]:
    if not path.is_file():
        raise AuditError(f"required baseline file is missing: {path}")
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuditError(f"cannot parse {path}: {exc}") from exc
    if not isinstance(payload, (dict, list)):
        raise AuditError(f"{path} must contain a JSON object or array")
    summary: dict[str, Any] = {
        "path": path.as_posix(),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "json_type": type(payload).__name__,
    }
    if isinstance(payload, dict):
        summary["top_level_keys"] = sorted(payload)
        if isinstance(payload.get("frames"), list):
            summary["frame_records"] = len(payload["frames"])
        if isinstance(payload.get("shots"), list):
            summary["shot_records"] = len(payload["shots"])
    else:
        summary["records"] = len(payload)
    return payload, summary


def _relative_or_absolute(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _video_info(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise AuditError(f"video is missing: {path}")
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise AuditError(f"OpenCV could not open video: {path}")
    fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
    frames = int(round(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0))
    width = int(round(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0.0))
    height = int(round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0.0))
    capture.release()
    return {
        "path": path.as_posix(),
        "bytes": path.stat().st_size,
        "fps": _round(fps),
        "frame_count": frames,
        "width": width,
        "height": height,
        "duration_s": _round(frames / fps) if fps > 0 else None,
    }


def _thumbnail(rgb: np.ndarray, size: tuple[int, int] = (288, 162)) -> Image.Image:
    image = Image.fromarray(rgb, "RGB")
    return ImageOps.fit(image, size, Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def _extract_requested_assets(
    video_path: Path,
    requested_frames: Iterable[int],
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    targets = sorted({int(frame) for frame in requested_frames if int(frame) >= 0})
    info = _video_info(video_path)
    if not targets:
        return {}, info
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise AuditError(f"OpenCV could not open video: {video_path}")
    assets: dict[int, dict[str, Any]] = {}
    target_set = set(targets)
    last_target = targets[-1]
    frame_index = 0
    while frame_index <= last_target:
        ok, bgr = capture.read()
        if not ok:
            break
        if frame_index in target_set:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            hashes = perceptual_hashes(rgb)
            assets[frame_index] = {
                "exposure": compute_exposure_metrics(rgb),
                **hashes,
                "_thumb": _thumbnail(rgb),
            }
        frame_index += 1
    capture.release()
    missing = sorted(target_set - set(assets))
    if missing:
        info["missing_requested_frames"] = missing
    return assets, info


def _sample_positions(start: int, frames: int) -> dict[str, int]:
    frames = max(1, int(frames))
    end = start + frames - 1
    return {
        "start": start,
        "middle": start + (frames - 1) // 2,
        "end": end,
    }


def _shot_at(shots: Sequence[dict[str, Any]], frame: int) -> dict[str, Any] | None:
    for shot in shots:
        start = int(shot.get("from") or 0)
        length = max(1, int(shot.get("frames") or 1))
        if start <= frame < start + length:
            return shot
    return None


def _bbox_measure(bbox: Any) -> dict[str, Any] | None:
    if not isinstance(bbox, dict):
        return None
    values = {
        key: _safe_float(bbox.get(key))
        for key in ("min_x", "max_x", "min_y", "max_y")
    }
    if any(value is None for value in values.values()):
        return None
    min_x = float(values["min_x"])
    max_x = float(values["max_x"])
    min_y = float(values["min_y"])
    max_y = float(values["max_y"])
    clip_min_x, clip_max_x = max(-1.0, min_x), min(1.0, max_x)
    clip_min_y, clip_max_y = max(-1.0, min_y), min(1.0, max_y)
    visible_width = max(0.0, clip_max_x - clip_min_x) / 2.0
    visible_height = max(0.0, clip_max_y - clip_min_y) / 2.0
    return {
        "height_fraction": visible_height,
        "area_fraction": visible_width * visible_height,
        "head_clipped": max_y > 1.0 + 1e-6,
        "feet_clipped": min_y < -1.0 - 1e-6,
        "intersects_frame": visible_width > 0.0 and visible_height > 0.0,
    }


def _subject_measure(row: dict[str, Any]) -> dict[str, Any] | None:
    camera = row.get("camera") if isinstance(row.get("camera"), dict) else {}
    subject = camera.get("subject") if isinstance(camera.get("subject"), dict) else {}
    subject_id = str(subject.get("id") or "")
    actors = row.get("actors") if isinstance(row.get("actors"), dict) else {}
    actor = actors.get(subject_id) if subject_id else None
    if not isinstance(actor, dict):
        return None
    measure = _bbox_measure(actor.get("bbox_ndc"))
    if measure is None or not measure["intersects_frame"]:
        return None
    measure["subject_id"] = subject_id
    measure["frame"] = int(row.get("frame") or 0)
    return measure


def _occupancy_stats(measures: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if not measures:
        return {
            "sample_count": 0,
            "bbox_height_fraction": {"min": None, "mean": None, "max": None},
            "bbox_area_fraction": {"min": None, "mean": None, "max": None},
            "clipped_head_frames": 0,
            "clipped_feet_frames": 0,
            "clipped_head_pct": 0.0,
            "clipped_feet_pct": 0.0,
        }
    heights = [float(item["height_fraction"]) for item in measures]
    areas = [float(item["area_fraction"]) for item in measures]
    heads = sum(bool(item["head_clipped"]) for item in measures)
    feet = sum(bool(item["feet_clipped"]) for item in measures)
    count = len(measures)
    return {
        "sample_count": count,
        "bbox_height_fraction": {
            "min": _round(min(heights)),
            "mean": _round(statistics.fmean(heights)),
            "max": _round(max(heights)),
        },
        "bbox_area_fraction": {
            "min": _round(min(areas)),
            "mean": _round(statistics.fmean(areas)),
            "max": _round(max(areas)),
        },
        "clipped_head_frames": heads,
        "clipped_feet_frames": feet,
        "clipped_head_pct": _round(100.0 * heads / count),
        "clipped_feet_pct": _round(100.0 * feet / count),
    }


def classify_frame(
    shot_type: str,
    *,
    subject_is_character: bool,
    height_fraction: float | None,
    area_fraction: float | None,
) -> str:
    """Classify composition from authored intent and measured occupancy."""
    shot_type = str(shot_type or "").lower()
    height = float(height_fraction or 0.0)
    area = float(area_fraction or 0.0)
    if subject_is_character and (
        shot_type in CLOSE_TYPES or height >= 0.48 or area >= 0.12
    ):
        return "character_closeup"
    if shot_type in WIDE_TYPES or (
        shot_type not in {"insert"} and height <= 0.32 and area <= 0.045
    ):
        return "scene_wide"
    return "medium_or_other"


def _motion_kinds(row: dict[str, Any]) -> dict[str, set[str]]:
    kinds: dict[str, set[str]] = defaultdict(set)
    actors = row.get("actors") if isinstance(row.get("actors"), dict) else {}
    for actor_id, actor in actors.items():
        if not isinstance(actor, dict):
            continue
        chunks = [
            actor.get("active_clip_name"),
            actor.get("anim_state"),
            actor.get("loco_state"),
            actor.get("dramatic_phase"),
        ]
        if isinstance(actor.get("clips"), list):
            chunks.extend(actor["clips"])
        text = " ".join(str(value or "").lower() for value in chunks)
        for kind, words in MOTION_WORDS.items():
            if any(word in text for word in words):
                kinds[kind].add(str(actor_id))
    props = row.get("props") if isinstance(row.get("props"), dict) else {}
    for prop_id, prop in props.items():
        if not isinstance(prop, dict):
            continue
        text = " ".join(
            str(prop.get(key) or "").lower()
            for key in ("state", "interaction_phase", "causal_state")
        )
        if any(word in text for word in MOTION_WORDS["handoff"]):
            kinds["handoff"].add(str(prop_id))
    return kinds


def _consecutive_windows(frames: Sequence[int], max_gap: int = 2) -> list[tuple[int, int]]:
    if not frames:
        return []
    ordered = sorted(set(int(frame) for frame in frames))
    windows: list[tuple[int, int]] = []
    start = previous = ordered[0]
    for frame in ordered[1:]:
        if frame - previous > max_gap:
            windows.append((start, previous))
            start = frame
        previous = frame
    windows.append((start, previous))
    return windows


def _linspace_frames(start: int, end: int, count: int = 5) -> list[int]:
    if end <= start:
        return [start]
    return sorted({int(round(value)) for value in np.linspace(start, end, count)})


def detect_motion_windows(
    rows: Sequence[dict[str, Any]],
    stage_result: dict[str, Any],
    total_frames: int,
) -> list[dict[str, Any]]:
    frame_sets: dict[str, list[int]] = defaultdict(list)
    subjects: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        frame = _safe_int(row.get("frame"))
        if frame is None:
            continue
        for kind, found_subjects in _motion_kinds(row).items():
            frame_sets[kind].append(frame)
            subjects[kind].update(found_subjects)
    windows: list[dict[str, Any]] = []
    for kind in ("walking", "turning", "handoff"):
        for start, end in _consecutive_windows(frame_sets.get(kind, [])):
            if kind != "handoff" and end - start < 2:
                continue
            windows.append(
                {
                    "kind": kind,
                    "start_frame": start,
                    "end_frame": end,
                    "duration_frames": end - start + 1,
                    "subjects": sorted(subjects.get(kind, set())),
                    "sample_frames": _linspace_frames(start, end),
                    "source": "qc_telemetry.json",
                }
            )
    for handoff in stage_result.get("handoffs") or []:
        if not isinstance(handoff, dict):
            continue
        center = _safe_int(handoff.get("frame"))
        if center is None:
            continue
        start, end = max(0, center - 12), min(max(0, total_frames - 1), center + 12)
        overlaps = any(
            item["kind"] == "handoff"
            and item["start_frame"] <= center <= item["end_frame"]
            for item in windows
        )
        if not overlaps:
            windows.append(
                {
                    "kind": "handoff",
                    "start_frame": start,
                    "end_frame": end,
                    "duration_frames": end - start + 1,
                    "subjects": sorted(
                        {
                            str(handoff.get("from") or ""),
                            str(handoff.get("to") or ""),
                            str(handoff.get("prop_id") or ""),
                        }
                        - {""}
                    ),
                    "sample_frames": _linspace_frames(start, end),
                    "source": "stage-result.json",
                }
            )
    windows.sort(key=lambda item: (item["start_frame"], item["kind"]))
    return windows


def _aggregate_exposure(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    exposures = [
        record["exposure"]
        for record in records
        if isinstance(record.get("exposure"), dict)
    ]
    keys = (
        "mean_luma",
        "luma_std",
        "blown_highlight_pct",
        "crushed_black_pct",
        "saturation_mean",
        "saturation_std",
        "low_saturation_pct",
        "high_saturation_pct",
    )
    result: dict[str, Any] = {"sampled_frame_count": len(exposures)}
    for key in keys:
        values = [float(item[key]) for item in exposures if item.get(key) is not None]
        result[key] = _round(statistics.fmean(values)) if values else None
    if exposures:
        result["mean_luma_range"] = {
            "min": _round(min(item["mean_luma"] for item in exposures)),
            "max": _round(max(item["mean_luma"] for item in exposures)),
        }
        result["worst_blown_highlight_pct"] = _round(
            max(item["blown_highlight_pct"] for item in exposures)
        )
        result["worst_crushed_black_pct"] = _round(
            max(item["crushed_black_pct"] for item in exposures)
        )
    else:
        result["mean_luma_range"] = {"min": None, "max": None}
        result["worst_blown_highlight_pct"] = None
        result["worst_crushed_black_pct"] = None
    return result


def _exposure_status(exposure: dict[str, Any]) -> str:
    mean_luma = float(exposure.get("mean_luma") or 0.0)
    blown = float(exposure.get("blown_highlight_pct") or 0.0)
    crushed = float(exposure.get("crushed_black_pct") or 0.0)
    if mean_luma < 18.0 or blown > 8.0 or crushed > 60.0:
        return "FAIL"
    if mean_luma < 32.0 or mean_luma > 215.0 or blown > 2.0 or crushed > 35.0:
        return "WARN"
    return "PASS"


def _qc_frame_map(qc_report: dict[str, Any]) -> dict[int, str]:
    rank = {"PASS": 0, "WARN": 1, "FAIL": 2}
    by_frame: dict[int, str] = {}
    for check in qc_report.get("checks") or []:
        if not isinstance(check, dict):
            continue
        for issue in check.get("issues") or []:
            if not isinstance(issue, dict):
                continue
            frame = _safe_int(issue.get("frame"))
            if frame is None:
                continue
            status = str(issue.get("severity") or check.get("status") or "WARN").upper()
            if rank.get(status, 0) > rank.get(by_frame.get(frame, "PASS"), 0):
                by_frame[frame] = status
    return by_frame


_NUMBER_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")


def _normalize_issue_message(message: str) -> str:
    return _NUMBER_PATTERN.sub("<n>", str(message)).strip()


def _summarize_qc(qc_report: dict[str, Any]) -> dict[str, Any]:
    causes: dict[tuple[str, str, str], dict[str, Any]] = {}
    checks: list[dict[str, Any]] = []
    for check in qc_report.get("checks") or []:
        if not isinstance(check, dict):
            continue
        check_id = str(check.get("id") or "unknown")
        checks.append(
            {
                "id": check_id,
                "name": check.get("name"),
                "status": str(check.get("status") or "UNKNOWN"),
                "issue_count": len(check.get("issues") or []),
                "frame_count": len(set(check.get("frames") or [])),
                "replan_hints": list(check.get("replan_hints") or []),
            }
        )
        for issue in check.get("issues") or []:
            if not isinstance(issue, dict):
                continue
            severity = str(issue.get("severity") or check.get("status") or "WARN").upper()
            message = str(issue.get("message") or "unspecified issue")
            key = (check_id, severity, _normalize_issue_message(message))
            item = causes.setdefault(
                key,
                {
                    "check": check_id,
                    "severity": severity,
                    "normalized_cause": key[2],
                    "example": message,
                    "count": 0,
                    "frames": [],
                    "subjects": set(),
                },
            )
            item["count"] += 1
            frame = _safe_int(issue.get("frame"))
            if frame is not None:
                item["frames"].append(frame)
            subject = str(issue.get("subject") or "")
            if subject:
                item["subjects"].add(subject)
    serialized_causes: list[dict[str, Any]] = []
    for item in causes.values():
        frames = item.pop("frames")
        subjects = item.pop("subjects")
        item["first_frame"] = min(frames) if frames else None
        item["last_frame"] = max(frames) if frames else None
        item["affected_unique_frames"] = len(set(frames))
        item["subjects"] = sorted(subjects)
        serialized_causes.append(item)
    serialized_causes.sort(
        key=lambda item: (
            {"FAIL": 0, "WARN": 1, "PASS": 2}.get(item["severity"], 3),
            item["check"],
            item["first_frame"] if item["first_frame"] is not None else -1,
        )
    )
    return {
        "status": str(qc_report.get("status") or "UNKNOWN"),
        "summary": dict(qc_report.get("summary") or {}),
        "checks": checks,
        "causes": serialized_causes,
        "failure_causes": [item for item in serialized_causes if item["severity"] == "FAIL"],
        "warning_causes": [item for item in serialized_causes if item["severity"] == "WARN"],
        "replan_suggestions": list(qc_report.get("replan_suggestions") or []),
    }


def _interaction_summary(doc: dict[str, Any]) -> dict[str, Any]:
    skip = {"frames", "ownership_log", "sound_cues", "device_timeline"}
    summary = {key: value for key, value in doc.items() if key not in skip}
    for key in skip:
        value = doc.get(key)
        summary[f"{key}_count"] = len(value) if isinstance(value, list) else 0
    return summary


def _recursive_metrics(
    value: Any,
    *,
    prefix: str = "",
    words: tuple[str, ...] = ("peak",),
) -> dict[str, float | int]:
    found: dict[str, float | int] = {}
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if any(word in str(key).lower() for word in words) and isinstance(
                child, (int, float)
            ):
                found[path] = child
            found.update(_recursive_metrics(child, prefix=path, words=words))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.update(
                _recursive_metrics(child, prefix=f"{prefix}[{index}]", words=words)
            )
    return found


def _performance_metrics(
    stage: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    total = int(result.get("total_frames") or stage.get("total_frames") or 0)
    elapsed = float(result.get("elapsed_sec") or 0.0)
    actors = stage.get("actors") if isinstance(stage.get("actors"), dict) else {}
    props = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    return {
        "completed": bool(result.get("completed")),
        "total_frames": total,
        "presented_frames": int(result.get("presented_frames") or 0),
        "elapsed_seconds": _round(elapsed),
        "timeline_fps": _round(result.get("fps") or stage.get("fps")),
        "measured_render_fps": _round(
            result.get("render_fps") or (total / elapsed if elapsed > 0 else None)
        ),
        "per_frame_ms": _round(1000.0 * elapsed / total) if total > 0 else None,
        "actor_models_declared": len(actors),
        "actor_models_loaded": int(result.get("loaded_actors") or 0),
        "prop_models_declared": len(props),
        "props_loaded": int(result.get("props_loaded") or 0),
        "props_failed": int(result.get("props_failed") or 0),
        "rover_loaded": bool(result.get("rover_loaded")),
        "rover_wheels": int(result.get("rover_wheels") or 0),
        "peak_metrics": _recursive_metrics(result, words=("peak", "maximum_memory")),
        "instrumentation_note": (
            "No peak counter was emitted by stage-result.json."
            if not _recursive_metrics(result, words=("peak", "maximum_memory"))
            else None
        ),
    }


def _is_equipment_shot(
    shot: dict[str, Any], actor_ids: set[str]
) -> bool:
    text = " ".join(
        str(shot.get(key) or "").lower()
        for key in (
            "id",
            "beat_id",
            "description",
            "shot_intent",
            "focus_target",
            "action_target",
            "primary_subject",
        )
    )
    if "slate" in text:
        return False
    if any(word in text for word in EQUIPMENT_WORDS):
        return True
    primary = str(shot.get("primary_subject") or shot.get("focus_target") or "")
    return str(shot.get("shot_type") or "").lower() == "insert" and primary not in actor_ids


def _public(value: Any) -> Any:
    """Remove runtime-only thumbnail/hash fields recursively."""
    if isinstance(value, dict):
        return {
            key: _public(child)
            for key, child in value.items()
            if not key.startswith("_")
        }
    if isinstance(value, list):
        return [_public(child) for child in value]
    if isinstance(value, tuple):
        return [_public(child) for child in value]
    if isinstance(value, set):
        return sorted(_public(child) for child in value)
    if isinstance(value, np.generic):
        return value.item()
    return value


def _file_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / (
            "arialbd.ttf" if bold else "arial.ttf"
        ),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        try:
            if path.is_file():
                return ImageFont.truetype(str(path), size)
        except OSError:
            pass
    return ImageFont.load_default()


def _status_color(status: str) -> tuple[int, int, int]:
    return {
        "FAIL": (210, 52, 55),
        "WARN": (225, 157, 45),
        "PASS": (74, 145, 98),
    }.get(str(status).upper(), (100, 112, 128))


def _draw_frame_cell(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    record: dict[str, Any],
    x: int,
    y: int,
    width: int,
    image_height: int,
    label_height: int,
) -> None:
    thumb = record.get("_thumb")
    if not isinstance(thumb, Image.Image):
        thumb = Image.new("RGB", (width - 12, image_height - 8), (30, 30, 34))
    thumb = ImageOps.fit(
        thumb.convert("RGB"),
        (width - 12, image_height - 8),
        Image.Resampling.LANCZOS,
    )
    frame_status = str(record.get("frame_qc_status") or "PASS")
    act_status = str(record.get("act_qc_status") or "UNKNOWN")
    exposure_status = str(record.get("exposure_status") or "PASS")
    worst = max(
        (frame_status, act_status, exposure_status),
        key=lambda value: {"PASS": 0, "WARN": 1, "FAIL": 2}.get(value, 0),
    )
    border = _status_color(worst)
    draw.rounded_rectangle(
        (x, y, x + width - 2, y + image_height + label_height - 2),
        radius=7,
        fill=(27, 30, 36),
        outline=border,
        width=4,
    )
    canvas.paste(thumb, (x + 6, y + 4))
    tags = list(record.get("highlight_tags") or [])
    if tags:
        ribbon = " | ".join(tags[:3])
        draw.rectangle((x + 6, y + 4, x + width - 6, y + 27), fill=(130, 22, 35))
        draw.text(
            (x + 11, y + 7),
            ribbon,
            font=_file_font(13, bold=True),
            fill=(255, 245, 245),
        )
    exposure = record.get("exposure") or {}
    act_short = str(record.get("act") or "act").replace("act", "A", 1)
    line1 = (
        f"{act_short} S{int(record.get('shot_index') or 0) + 1:02d} "
        f"{record.get('shot_type', 'unknown')} [{str(record.get('position') or 'P')[0].upper()}] "
        f"{_format_seconds(_safe_float(record.get('timestamp_s')))}"
    )
    line2 = (
        f"{record.get('classification', 'medium_or_other')} | "
        f"frame {frame_status} / act {act_status} / exp {exposure_status}"
    )
    line3 = (
        f"Y {float(exposure.get('mean_luma') or 0):.1f} "
        f"sd {float(exposure.get('luma_std') or 0):.1f}  "
        f"hi {float(exposure.get('blown_highlight_pct') or 0):.1f}% "
        f"lo {float(exposure.get('crushed_black_pct') or 0):.1f}%"
    )
    text_y = y + image_height + 3
    draw.text((x + 8, text_y), line1, font=_file_font(14, bold=True), fill=(240, 243, 247))
    draw.text((x + 8, text_y + 19), line2, font=_file_font(12), fill=(199, 207, 218))
    draw.text((x + 8, text_y + 36), line3, font=_file_font(12), fill=(172, 183, 197))


def build_contact_sheet(
    output_path: Path,
    frame_records: Sequence[dict[str, Any]],
    problem_records: Sequence[dict[str, Any]],
    motion_windows: Sequence[dict[str, Any]],
    *,
    max_motion_strips: int = 24,
) -> dict[str, Any]:
    """Render a labeled contact sheet from in-memory thumbnails."""
    columns = 6
    cell_width, image_height, label_height = 300, 166, 64
    cell_height = image_height + label_height + 10
    page_width = columns * cell_width + 40
    sample_rows = max(1, math.ceil(len(frame_records) / columns))
    problem_columns = 5
    problem_cell_width = (page_width - 40) // problem_columns
    problem_rows = math.ceil(len(problem_records) / problem_columns) if problem_records else 0

    selected_motion: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for window in motion_windows:
        grouped[(str(window.get("act")), str(window.get("kind")))].append(window)
    for key in sorted(grouped):
        longest = sorted(
            grouped[key], key=lambda item: (-int(item.get("duration_frames") or 0), item["start_frame"])
        )[:2]
        selected_motion.extend(longest)
    selected_motion = selected_motion[:max_motion_strips]
    motion_height = 160

    header_height = 108
    section_header = 48
    total_height = (
        header_height
        + section_header
        + sample_rows * cell_height
        + (section_header + problem_rows * cell_height if problem_rows else 0)
        + (section_header + len(selected_motion) * motion_height if selected_motion else 0)
        + 44
    )
    canvas = Image.new("RGB", (page_width, total_height), (18, 20, 25))
    draw = ImageDraw.Draw(canvas)
    draw.text(
        (24, 18),
        "M6 Frozen Baseline — Quantitative Contact Sheet",
        font=_file_font(29, bold=True),
        fill=(246, 248, 251),
    )
    draw.text(
        (25, 58),
        (
            f"{len(frame_records)} start/middle/end samples | "
            f"{len(problem_records)} highlighted problems | "
            f"{len(selected_motion)} telemetry motion strips"
        ),
        font=_file_font(17),
        fill=(178, 188, 201),
    )
    draw.text(
        (25, 82),
        "Borders combine frame QC, act QC, and measured exposure: green PASS, amber WARN, red FAIL.",
        font=_file_font(14),
        fill=(142, 154, 171),
    )
    y = header_height

    draw.rectangle((0, y, page_width, y + section_header), fill=(32, 37, 46))
    draw.text(
        (24, y + 12),
        "Every shot: representative start / middle / end",
        font=_file_font(18, bold=True),
        fill=(231, 235, 241),
    )
    y += section_header
    for index, record in enumerate(frame_records):
        row, column = divmod(index, columns)
        _draw_frame_cell(
            canvas,
            draw,
            record,
            20 + column * cell_width,
            y + row * cell_height,
            cell_width - 2,
            image_height,
            label_height,
        )
    y += sample_rows * cell_height

    if problem_rows:
        draw.rectangle((0, y, page_width, y + section_header), fill=(55, 31, 39))
        draw.text(
            (24, y + 12),
            "Highlighted evidence: close-ups, medlab, QC failures, crops, repeated equipment",
            font=_file_font(18, bold=True),
            fill=(249, 229, 232),
        )
        y += section_header
        for index, record in enumerate(problem_records):
            row, column = divmod(index, problem_columns)
            _draw_frame_cell(
                canvas,
                draw,
                record,
                20 + column * problem_cell_width,
                y + row * cell_height,
                problem_cell_width - 3,
                image_height,
                label_height,
            )
        y += problem_rows * cell_height

    if selected_motion:
        draw.rectangle((0, y, page_width, y + section_header), fill=(29, 46, 54))
        draw.text(
            (24, y + 12),
            "Telemetry-derived motion strips",
            font=_file_font(18, bold=True),
            fill=(225, 240, 245),
        )
        y += section_header
        label_width = 285
        strip_width = page_width - label_width - 30
        for window in selected_motion:
            draw.rounded_rectangle(
                (18, y + 4, page_width - 18, y + motion_height - 7),
                radius=7,
                fill=(27, 32, 38),
                outline=(72, 98, 108),
                width=2,
            )
            label = (
                f"{str(window.get('act')).replace('act', 'A', 1)} "
                f"{str(window.get('kind')).upper()}\n"
                f"frames {window.get('start_frame')}–{window.get('end_frame')} "
                f"({window.get('duration_frames')}f)\n"
                f"{', '.join(window.get('subjects') or [])[:34]}"
            )
            draw.multiline_text(
                (31, y + 27),
                label,
                font=_file_font(15, bold=True),
                fill=(220, 227, 235),
                spacing=7,
            )
            thumbs = [thumb for thumb in window.get("_thumbs", []) if isinstance(thumb, Image.Image)]
            count = max(1, len(thumbs))
            each_width = strip_width // count
            for index, thumb in enumerate(thumbs):
                fitted = ImageOps.fit(
                    thumb.convert("RGB"),
                    (each_width - 7, 126),
                    Image.Resampling.LANCZOS,
                )
                canvas.paste(fitted, (label_width + index * each_width, y + 15))
            y += motion_height

    draw.text(
        (24, total_height - 30),
        "Source: media/m6_3d/episode_demo • frame images decoded with OpenCV • no renderer files modified",
        font=_file_font(13),
        fill=(128, 140, 156),
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, "JPEG", quality=91, optimize=True, progressive=True)
    return {
        "path": output_path.as_posix(),
        "width": page_width,
        "height": total_height,
        "shot_sample_cells": len(frame_records),
        "highlight_cells": len(problem_records),
        "motion_strips_displayed": len(selected_motion),
        "motion_windows_detected": len(motion_windows),
    }


def _module_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    excluded_anywhere = {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
    excluded_top_level = {"dist", "build", "media", "outputs"}
    result: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".py", ".gd"}:
            continue
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        # Worker has a top-level media artifact tree, but SoundBookCF also has
        # a real source package named soundstorywriter/media.  Excluding every
        # path component called "media" would silently drop the bridge modules
        # this migration plan is specifically required to inventory.
        if any(part in excluded_anywhere for part in relative.parts):
            continue
        if relative.parts and relative.parts[0] in excluded_top_level:
            continue
        result.append(path)
    return sorted(result, key=lambda path: path.relative_to(root).as_posix().lower())


def _worker_decision(relative: str) -> tuple[str, str]:
    lower = relative.lower()
    name = Path(relative).name.lower()
    if "/test" in f"/{lower}" or name.startswith("test_"):
        return "REUSE", "Keep as regression coverage; update fixtures only when cinematic contracts change."
    if lower.startswith(".tmp/"):
        return "DEPRECATE_IN_CINEMATIC", "One-off probe/debug module; exclude from the supported cinematic path."
    if lower.startswith("godot/player/") or lower.startswith("godot/probe/") or lower.startswith("godot/tools/"):
        return "DEPRECATE_IN_CINEMATIC", "Legacy 2D Godot path is superseded by the godot3d cinematic runtime."
    if lower.startswith("godot3d/tools/"):
        return "REUSE", "Retain as 3D asset/runtime validation tooling."
    if lower.startswith("godot3d/player/"):
        if name in {
            "main.gd",
            "prop_system.gd",
            "performance_controller.gd",
            "scene_event_controller.gd",
            "character3d.gd",
            "bay.gd",
            "facial_controller.gd",
            "lighting_profiles.gd",
        }:
            return "EXTEND", "Core 3D runtime; add cinematic telemetry, QC gates, and shot-specific behavior."
        return "REUSE", "Existing 3D runtime support remains compatible with the cinematic path."
    if lower.startswith("renderer/"):
        if name in {
            "cinematic_director.py",
            "dramatic_director.py",
            "prepare_stage3d.py",
            "scene_layout.py",
            "performance_planner.py",
            "semantic_animation_library.py",
            "retro_art_profile.py",
            "sound_events.py",
        }:
            return "EXTEND", "Core shot/stage planning module; add measured novelty, framing, and interaction constraints."
        if name == "mux.py":
            return "REUSE", "Stable media mux boundary; consume only QC-approved render outputs."
        if any(token in lower for token in ("side_", "whole_plate", "cutout", "flash_doll", "rig_mesh", "prepare_stage.py")):
            return "DEPRECATE_IN_CINEMATIC", "Legacy 2D/cutout renderer is not part of the 3D cinematic route."
        return "REUSE", "Retain utility or test support unless its caller is removed."
    if lower.startswith("manju/"):
        return "DEPRECATE_IN_CINEMATIC", "Experimental board/slicing path is outside the supported cinematic pipeline."
    if lower.startswith("tools/"):
        if name == "gen_episode_demo.py":
            return "REPLACE_UNDER_CINEMATIC", "Replace demo-only assembly with a manifest-driven, QC-gated episode orchestrator."
        if name in {"render_episode3d.py", "qc_pipeline.py", "artistic_qc.py"}:
            return "EXTEND", "Add hard acceptance gates and the shot-level quantitative checks from this audit."
        if name.startswith(("gen_retro_", "gen_action_", "gen_motion_", "gen_interaction_", "experiment_", "preview_")):
            return "DEPRECATE_IN_CINEMATIC", "Keep only as an experiment; do not route production cinematic episodes through it."
        if name in {"baseline_audit.py", "test_baseline_audit.py"}:
            return "REUSE", "M7 baseline evidence and regression contract."
        return "REUSE", "Asset preparation or operational utility remains usable by the cinematic pipeline."
    return "REUSE", "No cinematic-specific replacement is required."


def _cf_decision(relative: str) -> tuple[str, str]:
    lower = relative.lower()
    name = Path(relative).name.lower()
    if "/test" in f"/{lower}" or name.startswith("test_"):
        return "REUSE", "Keep as bridge/application regression coverage."
    if "/media/cinematic/" in f"/{lower}":
        if name in {"composer.py", "camera.py", "parallax.py", "atmosphere.py", "transitions.py"}:
            return "EXTEND", "Primary CF cinematic layer; pass shot intent/QC metadata into the Worker bridge."
        return "REUSE", "Cinematic package support module remains part of the target route."
    if name == "video_composer.py":
        return "EXTEND", "Bridge entry point; select the Worker cinematic renderer and enforce returned QC status."
    if name in {"scene_composer.py", "shots.py", "video.py", "timeline.py"}:
        return "EXTEND", "Extend the shot contract with stable IDs, occupancy targets, and acceptance metadata."
    if name in {"ffmpeg.py", "subtitles.py", "dims.py"}:
        return "REUSE", "Stable media boundary shared by existing and cinematic outputs."
    if any(token in lower for token in ("puppet", "frame_animator", "sprite", "godot/puppet")):
        return "DEPRECATE_IN_CINEMATIC", "Legacy puppet/sprite route remains fallback-only, not the cinematic production route."
    if "/godot/" in f"/{lower}":
        return "REPLACE_UNDER_CINEMATIC", "Replace the legacy Godot bridge payload with the stage3d cinematic contract."
    return "REUSE", "Application/domain module is renderer-agnostic and remains unchanged."


def build_migration_plan(worker_root: Path, cf_root: Path) -> tuple[str, dict[str, Any]]:
    modules: list[dict[str, Any]] = []
    for repository, root, classifier in (
        ("SoundBookWorker", worker_root, _worker_decision),
        ("SoundBookCF", cf_root, _cf_decision),
    ):
        for path in _module_files(root):
            relative = path.relative_to(root).as_posix()
            decision, rationale = classifier(relative)
            modules.append(
                {
                    "repository": repository,
                    "module": relative,
                    "language": "Python" if path.suffix.lower() == ".py" else "GDScript",
                    "decision": decision,
                    "rationale": rationale,
                }
            )
    counts = Counter(item["decision"] for item in modules)
    repo_counts = Counter(item["repository"] for item in modules)
    lines = [
        "# M6 → M7 Cinematic Migration Plan",
        "",
        "This is a complete source inventory of Python and GDScript modules in "
        "`SoundBookWorker` and the `SoundBookCF` producer/bridge, excluding generated, "
        "dependency, media, and output directories. Decisions are scoped to the new "
        "cinematic route; `DEPRECATE_IN_CINEMATIC` does not require deleting a legacy fallback.",
        "",
        "## Decision policy",
        "",
        "- **REUSE** — retain the module and its public contract.",
        "- **EXTEND** — retain it, adding shot/QC/bridge behavior.",
        "- **REPLACE_UNDER_CINEMATIC** — keep legacy callers, but route cinematic work to a new implementation.",
        "- **DEPRECATE_IN_CINEMATIC** — exclude from the supported cinematic route.",
        "",
        "## Inventory summary",
        "",
        f"- Modules inventoried: **{len(modules)}** "
        f"(SoundBookWorker {repo_counts['SoundBookWorker']}, SoundBookCF {repo_counts['SoundBookCF']}).",
        "- Decisions: " + ", ".join(
            f"**{key} {counts.get(key, 0)}**"
            for key in ("REUSE", "EXTEND", "REPLACE_UNDER_CINEMATIC", "DEPRECATE_IN_CINEMATIC")
        )
        + ".",
        "",
        "## Module-by-module decisions",
        "",
        "| Repository | Module | Language | Decision | Engineering action |",
        "|---|---|---:|---|---|",
    ]
    for item in modules:
        escaped_reason = str(item["rationale"]).replace("|", "\\|")
        lines.append(
            f"| {item['repository']} | `{item['module']}` | {item['language']} | "
            f"**{item['decision']}** | {escaped_reason} |"
        )
    lines.extend(
        [
            "",
            "## Required sequencing",
            "",
            "1. Extend the CF shot contract and `video_composer.py` bridge first.",
            "2. Extend Worker stage/director telemetry and hard QC acceptance.",
            "3. Add visual novelty, bbox framing, interaction-contact, and exposure gates.",
            "4. Switch cinematic orchestration away from `gen_episode_demo.py`.",
            "5. Keep legacy paths available only as explicit fallback modes until parity tests pass.",
            "",
        ]
    )
    inventory = {
        "module_count": len(modules),
        "repository_counts": dict(repo_counts),
        "decision_counts": dict(counts),
        "modules": modules,
    }
    return "\n".join(lines), inventory


def _markdown_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    result = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for row in rows:
        result.append(
            "| "
            + " | ".join(str(value).replace("|", "\\|") for value in row)
            + " |"
        )
    return result


def build_audit_markdown(metrics: dict[str, Any]) -> str:
    shots = metrics["shot_duration"]
    duplicates = metrics["duplicate_detection"]
    exposure = metrics["exposure"]
    occupancy = metrics["subject_occupancy"]
    qc = metrics["existing_qc"]
    performance = metrics["render_performance"]
    classifications = metrics["frame_classification"]["overall"]
    equipment = duplicates["equipment_console_shots"]
    overall_occ = occupancy["overall"]
    overall_exp = exposure["overall"]
    overall_perf = performance["overall"]

    lines = [
        "# Frozen M6 Baseline Engineering Audit",
        "",
        f"Generated from `{metrics['baseline']['root']}`. This is a measurement of the "
        "frozen four-act artifact, not a renderer change.",
        "",
        "## Executive finding",
        "",
        f"- **{shots['overall']['count']} authored shots** over "
        f"**{shots['overall']['total_s']:.2f} s**; mean "
        f"**{shots['overall']['mean_s']:.2f} s**, median "
        f"**{shots['overall']['median_s']:.2f} s**.",
        f"- Existing QC statuses are **{qc['status_counts'].get('PASS', 0)} PASS / "
        f"{qc['status_counts'].get('WARN', 0)} WARN / "
        f"{qc['status_counts'].get('FAIL', 0)} FAIL**. "
        f"`act2_medlab` and `act4_bay` are present in the joined `episode_demo.mp4` "
        "despite FAIL reports.",
        f"- {duplicates['near_duplicate_shot_pair_count']} cross-shot perceptual near-duplicate "
        f"pairs were measured; **{equipment['near_duplicate_pair_count']}** involve "
        f"equipment/console candidates ({equipment['repeated_candidate_count']} repeated "
        f"shots out of {equipment['candidate_count']}).",
        f"- Subject bbox telemetry reports **{overall_occ['clipped_head_frames']} head-clipped** "
        f"and **{overall_occ['clipped_feet_frames']} feet-clipped** primary-subject frames, "
        "which existing center-point framing QC does not reject.",
        f"- Sampled images average **{overall_exp['mean_luma']:.2f} luma**, "
        f"**{overall_exp['crushed_black_pct']:.2f}% crushed black**, and "
        f"**{overall_exp['blown_highlight_pct']:.2f}% blown highlight**.",
        "",
        "## Act-level evidence",
        "",
    ]
    act_rows = []
    for act in ACTS:
        act_qc = qc["by_act"][act]
        act_occ = occupancy["by_act"][act]
        act_exp = exposure["by_act"][act]
        act_perf = performance["by_act"][act]
        act_rows.append(
            (
                act,
                act_qc["status"],
                shots["by_act"][act]["count"],
                f"{shots['by_act'][act]['total_s']:.2f}",
                f"{act_exp['mean_luma']:.1f}",
                f"{act_exp['crushed_black_pct']:.1f}%",
                f"{act_occ['clipped_head_frames']} / {act_occ['clipped_feet_frames']}",
                f"{act_perf['measured_render_fps']:.2f}",
            )
        )
    lines.extend(
        _markdown_table(
            (
                "Act",
                "QC",
                "Shots",
                "Duration s",
                "Mean luma",
                "Crushed",
                "Head / feet clips",
                "Render FPS",
            ),
            act_rows,
        )
    )
    lines.extend(
        [
            "",
            "## Shot pacing and composition",
            "",
            f"Classification of the {sum(classifications.values())} extracted start/middle/end "
            f"frames: **{classifications.get('character_closeup', 0)} character close-up**, "
            f"**{classifications.get('scene_wide', 0)} scene wide**, and "
            f"**{classifications.get('medium_or_other', 0)} medium/other**. Classification "
            "combines `stage3d.json` shot type with the primary subject's clipped NDC bbox "
            "height and area from `qc_telemetry.json`.",
            "",
        ]
    )
    hist_rows = [
        (item["label_s"], item["count"]) for item in shots["overall"]["histogram"]
    ]
    lines.extend(_markdown_table(("Duration bin (s)", "Shot count"), hist_rows))
    longest = sorted(
        metrics["shots"],
        key=lambda item: (-float(item["duration_s"]), item["shot_key"]),
    )[:8]
    lines.extend(["", "Longest authored shots:"])
    for item in longest:
        lines.append(
            f"- `{item['shot_key']}` — {item['duration_s']:.2f} s, "
            f"`{item['shot_type']}`, classified `{item['classification']}`."
        )

    lines.extend(
        [
            "",
            "## Repetition and visual novelty",
            "",
            f"dHash ≤ {duplicates['thresholds']['dhash']} and aHash ≤ "
            f"{duplicates['thresholds']['ahash']} define a near duplicate. "
            f"The audit compared {duplicates['sampled_frame_count']} shot samples and "
            f"{duplicates['shot_representative_count']} middle-frame shot representatives.",
            "",
            f"- Near-duplicate extracted-frame pairs: **{duplicates['near_duplicate_frame_pair_count']}** "
            f"({duplicates['cross_shot_frame_pair_count']} cross-shot).",
            f"- Near-duplicate shot representative pairs: **{duplicates['near_duplicate_shot_pair_count']}**.",
            f"- Equipment/console candidates: **{equipment['candidate_count']}**; repeated candidates: "
            f"**{equipment['repeated_candidate_count']}**; pairs: "
            f"**{equipment['near_duplicate_pair_count']}**.",
        ]
    )
    for group in equipment.get("groups", [])[:8]:
        lines.append("- Repeated equipment group: " + ", ".join(f"`{item}`" for item in group))
    if not equipment.get("groups"):
        lines.append(
            "- No cross-shot equipment group crossed both hash thresholds; within-shot static "
            "repetition is still counted in the frame-pair total."
        )

    lines.extend(
        [
            "",
            "## Exposure and color",
            "",
            "Metrics use Rec.709 luma per decoded pixel. Highlights are `luma > 245`; "
            "crushed blacks are `luma < 10`; saturation is HSV saturation on 0–1.",
            "",
        ]
    )
    exposure_rows = []
    for act in ACTS:
        item = exposure["by_act"][act]
        exposure_rows.append(
            (
                act,
                f"{item['mean_luma']:.2f}",
                f"{item['luma_std']:.2f}",
                f"{item['blown_highlight_pct']:.2f}%",
                f"{item['crushed_black_pct']:.2f}%",
                f"{item['saturation_mean']:.3f}",
            )
        )
    lines.extend(
        _markdown_table(
            ("Act", "Mean luma", "Luma std", "Blown", "Crushed", "Mean saturation"),
            exposure_rows,
        )
    )

    lines.extend(
        [
            "",
            "## Subject occupancy and cropping",
            "",
            "`qc_telemetry.json` supplies actor `bbox_ndc`; the audit intersects it with "
            "the visible NDC square before computing height/area. `max_y > 1` counts as a "
            "head crop and `min_y < -1` as a feet crop.",
            "",
        ]
    )
    occupancy_rows = []
    for act in ACTS:
        item = occupancy["by_act"][act]
        reported = occupancy["interaction_reported_head_cropped_frames"][act]
        occupancy_rows.append(
            (
                act,
                item["sample_count"],
                f"{item['bbox_height_fraction']['min']:.3f} / "
                f"{item['bbox_height_fraction']['mean']:.3f} / "
                f"{item['bbox_height_fraction']['max']:.3f}",
                f"{item['bbox_area_fraction']['min']:.3f} / "
                f"{item['bbox_area_fraction']['mean']:.3f} / "
                f"{item['bbox_area_fraction']['max']:.3f}",
                item["clipped_head_frames"],
                item["clipped_feet_frames"],
                reported,
            )
        )
    lines.extend(
        _markdown_table(
            (
                "Act",
                "Samples",
                "Height min/mean/max",
                "Area min/mean/max",
                "BBox head clips",
                "BBox feet clips",
                "Interaction head clips",
            ),
            occupancy_rows,
        )
    )

    lines.extend(["", "## Existing QC failures and warnings", ""])
    for act in ACTS:
        item = qc["by_act"][act]
        lines.append(
            f"### {act} — {item['status']} "
            f"({item['summary'].get('pass', 0)} pass / "
            f"{item['summary'].get('warn', 0)} warn / "
            f"{item['summary'].get('fail', 0)} fail)"
        )
        lines.append("")
        causes = item["failure_causes"] + item["warning_causes"]
        if not causes:
            lines.append("- No existing QC causes.")
        for cause in causes:
            span = (
                f"frames {cause['first_frame']}–{cause['last_frame']}"
                if cause["first_frame"] is not None
                else "no frame"
            )
            lines.append(
                f"- **{cause['severity']} `{cause['check']}`**: "
                f"{cause['example']} ({cause['count']} records, {span}; "
                f"subjects {', '.join(cause['subjects']) or 'n/a'})."
            )
        lines.append("")

    joined = qc["joined_episode"]
    lines.extend(
        [
            "## Final assembly acceptance gap",
            "",
            f"`episode_demo.mp4` exists ({joined['duration_s']:.2f} s) and its duration "
            f"{'matches' if joined['duration_matches_act_sum'] else 'does not match'} the "
            f"{joined['act_duration_sum_s']:.2f} s act sum within the audit tolerance. "
            f"The frozen directory therefore packages failed acts: "
            f"{', '.join(joined['joined_failed_acts'])}.",
            "",
            "`tools/gen_episode_demo.py::render_and_join` relies on subprocess return codes, "
            "while `join_acts` accepts a list of videos and does not re-open each "
            "`qc_report.json`. `pipeline_report.json` records production core and models but "
            "contains no immutable QC acceptance manifest. A stale/re-run/alternate join can "
            "therefore coexist with later FAIL reports, exactly as this frozen baseline does.",
            "",
            "## Render performance",
            "",
            f"The four renders presented **{overall_perf['total_frames']} frames** in "
            f"**{overall_perf['elapsed_seconds']:.2f} s** of recorded engine time "
            f"(aggregate **{overall_perf['measured_render_fps']:.2f} FPS**, "
            f"**{overall_perf['per_frame_ms']:.2f} ms/frame**). "
            "The stage results report actor/prop/model counts but no peak memory/GPU counter; "
            "the missing peak instrumentation is explicit in `BASELINE_METRICS.json`.",
            "",
            "## Root-cause traceability",
            "",
            "1. **Center-point framing hides crops.** "
            "`tools/qc_pipeline.py::_check_framing` validates `camera.subject.ndc_x/ndc_y` "
            "and occlusion, not actor bbox edges. `godot3d/player` telemetry and "
            "`interaction_audit.json` expose crops that can coexist with a PASS "
            "`subject_framing` check.",
            "2. **Geometric legality is not visual novelty.** "
            "`renderer/cinematic_director.py::CinematicDirector.plan_beat` scores wall, "
            "door, occlusion, axis and framing constraints. "
            "`renderer/dramatic_director.py::DramaticDirector._partition_beat` controls "
            "pacing/intents, but neither applies perceptual-distance penalties against "
            "earlier equipment/console compositions.",
            "3. **Interaction state can advance without convincing contact.** "
            "`godot3d/player/prop_system.gd::_eval_causal_handoff`, "
            "`_commit_contact`, `_record_frame_metric`, and `_measure_hand_gaps` produce "
            "the measured act2 teleport and act4 sustained hand-gap failures. Act4 later "
            "reports `device_online=true`, so causal state success alone is insufficient.",
            "4. **Exposure QC is sparse.** `tools/qc_pipeline.py::_check_exposure` evaluates "
            "preselected review stills. This audit decodes start/middle/end of every shot, "
            "so act- and shot-level distributions reveal crushed/highlight behavior that a "
            "small review set can miss.",
            "5. **Close-up capability checking is semantically under-specified.** "
            "`tools/qc_pipeline.py::_check_animation` derives a close-up subject and then "
            "checks character capabilities; non-character close-up intents such as "
            "`table_impact` produce repeated unknown-capability warnings rather than an "
            "equipment-specific sharpness/composition check.",
            "",
            "## M7 acceptance changes",
            "",
            "- Reject final assembly if any act QC status is FAIL; embed source report hashes "
            "and accepted status in the final manifest.",
            "- Promote bbox edge checks (head, feet, subtitle overlap) into hard framing gates.",
            "- Add dHash/aHash novelty penalties for repeated inserts and console/equipment views.",
            "- Require handoff contact and socket errors below thresholds before ownership/device state commits.",
            "- Sample exposure at every shot start/middle/end and gate act-level tails, not only averages.",
            "- Record peak RSS/VRAM, model/triangle counts, and decode/render wall time in stage results.",
            "",
            "## Artifacts and reproducibility",
            "",
            "- `outputs/baseline/BASELINE_METRICS.json` — machine-readable metrics and source hashes.",
            "- `outputs/baseline/BASELINE_CONTACT_SHEET.jpg` — all shot triplets, problems, and motion strips.",
            "- `outputs/baseline/MIGRATION_PLAN.md` — complete Python/GDScript module inventory and decisions.",
            "- Re-run with `python tools/m7/baseline_audit.py` from `SoundBookWorker`.",
            "",
            "Perceptual hashes measure image similarity, not semantic identity. Occupancy uses "
            "the renderer's NDC bbox approximation. Exposure is based on three decoded samples "
            "per shot; telemetry-derived problem and motion frames are displayed additionally.",
            "",
        ]
    )
    return "\n".join(lines)


def _episode_join_metrics(
    baseline_dir: Path,
    act_videos: dict[str, dict[str, Any]],
    qc_by_act: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    episode = baseline_dir / "episode_demo.mp4"
    info = _video_info(episode)
    act_sum = sum(float(item.get("duration_s") or 0.0) for item in act_videos.values())
    failed = [act for act in ACTS if qc_by_act[act]["status"] == "FAIL"]
    difference = abs(float(info.get("duration_s") or 0.0) - act_sum)
    concat_path = baseline_dir / "concat.txt"
    concat_entries: list[str] = []
    if concat_path.is_file():
        try:
            concat_entries = [
                line.strip()
                for line in concat_path.read_text(encoding="utf-8-sig").splitlines()
                if line.strip()
            ]
        except OSError:
            concat_entries = []
    return {
        **info,
        "act_duration_sum_s": _round(act_sum),
        "duration_delta_s": _round(difference),
        "duration_matches_act_sum": difference <= 1.0,
        "joined_failed_acts": failed,
        "failed_acts_joined": bool(failed and episode.is_file()),
        "concat_entries": concat_entries,
        "evidence_basis": (
            "episode_demo.mp4 exists beside all four act videos; its decoded duration is "
            "compared with the sum of the four decoded act durations."
        ),
    }


def _overall_performance(by_act: dict[str, dict[str, Any]]) -> dict[str, Any]:
    total_frames = sum(int(item["total_frames"]) for item in by_act.values())
    elapsed = sum(float(item["elapsed_seconds"]) for item in by_act.values())
    return {
        "total_frames": total_frames,
        "presented_frames": sum(int(item["presented_frames"]) for item in by_act.values()),
        "elapsed_seconds": _round(elapsed),
        "measured_render_fps": _round(total_frames / elapsed) if elapsed > 0 else None,
        "per_frame_ms": _round(1000.0 * elapsed / total_frames) if total_frames else None,
        "actor_models_loaded_sum": sum(int(item["actor_models_loaded"]) for item in by_act.values()),
        "props_loaded_sum": sum(int(item["props_loaded"]) for item in by_act.values()),
        "rover_wheels_sum": sum(int(item["rover_wheels"]) for item in by_act.values()),
        "peak_metrics_available": any(bool(item["peak_metrics"]) for item in by_act.values()),
    }


def _make_problem_record(
    *,
    act: str,
    frame: int,
    shot: dict[str, Any],
    shot_index: int,
    fps: float,
    asset: dict[str, Any],
    classification: str,
    act_status: str,
    frame_status: str,
    tags: Sequence[str],
) -> dict[str, Any]:
    return {
        "sample_id": f"{act}:problem:{frame}",
        "act": act,
        "frame": frame,
        "timestamp_s": _round(frame / fps) if fps > 0 else None,
        "position": "problem",
        "shot_index": shot_index,
        "shot_id": shot.get("id"),
        "shot_key": f"{act}:{shot.get('id') or shot_index}",
        "shot_type": str(shot.get("shot_type") or shot.get("type") or "unknown"),
        "classification": classification,
        "act_qc_status": act_status,
        "frame_qc_status": frame_status,
        "exposure_status": _exposure_status(asset["exposure"]),
        "exposure": asset["exposure"],
        "dhash": asset["dhash"],
        "ahash": asset["ahash"],
        "_dhash_int": asset["_dhash_int"],
        "_ahash_int": asset["_ahash_int"],
        "_thumb": asset["_thumb"],
        "highlight_tags": list(tags),
    }


def run_audit(
    baseline_dir: Path = DEFAULT_BASELINE,
    output_dir: Path = DEFAULT_OUTPUT,
    *,
    worker_root: Path = ROOT,
    cf_root: Path = DEFAULT_CF_ROOT,
    dhash_threshold: int = 8,
    ahash_threshold: int = 10,
    max_motion_strips: int = 24,
) -> dict[str, Any]:
    baseline_dir = Path(baseline_dir).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    worker_root = Path(worker_root).expanduser().resolve()
    cf_root = Path(cf_root).expanduser().resolve()
    if not baseline_dir.is_dir():
        raise AuditError(f"baseline directory is missing: {baseline_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    pipeline_report, pipeline_file = _read_json(baseline_dir / "pipeline_report.json")
    if not isinstance(pipeline_report, dict):
        raise AuditError("pipeline_report.json must contain an object")

    parsed_files: list[dict[str, Any]] = []
    pipeline_file["path"] = _relative_or_absolute(
        baseline_dir / "pipeline_report.json", baseline_dir
    )
    parsed_files.append(pipeline_file)

    shots_all: list[dict[str, Any]] = []
    frame_records: list[dict[str, Any]] = []
    problem_records: list[dict[str, Any]] = []
    motion_windows_all: list[dict[str, Any]] = []
    occupancy_measures_all: list[dict[str, Any]] = []
    exposure_by_act: dict[str, dict[str, Any]] = {}
    occupancy_by_act: dict[str, dict[str, Any]] = {}
    occupancy_by_shot: dict[str, dict[str, Any]] = {}
    performance_by_act: dict[str, dict[str, Any]] = {}
    qc_by_act: dict[str, dict[str, Any]] = {}
    interaction_by_act: dict[str, dict[str, Any]] = {}
    video_by_act: dict[str, dict[str, Any]] = {}
    duration_by_act: dict[str, dict[str, Any]] = {}
    classification_by_act: dict[str, Counter[str]] = {}
    assets_by_act: dict[str, dict[int, dict[str, Any]]] = {}
    shot_docs_by_act: dict[str, list[dict[str, Any]]] = {}

    for act in ACTS:
        act_dir = baseline_dir / act
        docs: dict[str, dict[str, Any]] = {}
        for filename in REQUIRED_ACT_FILES:
            payload, file_summary = _read_json(act_dir / filename)
            if not isinstance(payload, dict):
                raise AuditError(f"{act}/{filename} must contain an object")
            docs[filename] = payload
            file_summary["path"] = f"{act}/{filename}"
            parsed_files.append(file_summary)

        stage = docs["stage3d.json"]
        result = docs["stage-result.json"]
        qc_report = docs["qc_report.json"]
        telemetry = docs["qc_telemetry.json"]
        interaction = docs["interaction_audit.json"]
        rows = telemetry.get("frames") if isinstance(telemetry.get("frames"), list) else []
        rows = [row for row in rows if isinstance(row, dict)]
        fps = float(stage.get("fps") or telemetry.get("fps") or result.get("fps") or 24.0)
        total_frames = int(
            stage.get("total_frames")
            or result.get("total_frames")
            or len(rows)
            or 0
        )
        actor_ids = set(
            (stage.get("actors") or {}).keys()
            if isinstance(stage.get("actors"), dict)
            else []
        )
        shots = [
            shot for shot in stage.get("shots") or [] if isinstance(shot, dict)
        ]
        shots.sort(key=lambda shot: int(shot.get("from") or 0))
        if not shots:
            raise AuditError(f"{act}/stage3d.json has no shots")
        shot_docs_by_act[act] = shots

        measures = [
            measure
            for row in rows
            for measure in [_subject_measure(row)]
            if measure is not None
        ]
        measure_by_frame = {int(item["frame"]): item for item in measures}
        occupancy_measures_all.extend({"act": act, **item} for item in measures)
        occupancy_by_act[act] = _occupancy_stats(measures)
        interaction_by_act[act] = _interaction_summary(interaction)
        qc_summary = _summarize_qc(qc_report)
        qc_by_act[act] = qc_summary
        qc_frames = _qc_frame_map(qc_report)
        performance_by_act[act] = _performance_metrics(stage, result)

        motion_windows = detect_motion_windows(rows, result, total_frames)
        for index, window in enumerate(motion_windows):
            window["act"] = act
            window["window_id"] = f"{act}:{window['kind']}:{index}"
            shot = _shot_at(shots, int(window["start_frame"]))
            window["shot_id"] = shot.get("id") if shot else None
        motion_windows_all.extend(motion_windows)

        requested: set[int] = set()
        act_shots: list[dict[str, Any]] = []
        for shot_index, shot in enumerate(shots):
            start = int(shot.get("from") or 0)
            frames = max(1, int(shot.get("frames") or 1))
            sample_positions = _sample_positions(start, frames)
            requested.update(sample_positions.values())
            shot_measures = [
                item for item in measures if start <= int(item["frame"]) < start + frames
            ]
            occ = _occupancy_stats(shot_measures)
            shot_key = f"{act}:{shot.get('id') or shot_index}"
            occupancy_by_shot[shot_key] = occ
            height = occ["bbox_height_fraction"]["mean"]
            area = occ["bbox_area_fraction"]["mean"]
            primary = str(shot.get("primary_subject") or shot.get("focus_target") or "")
            shot_type = str(shot.get("shot_type") or shot.get("type") or "unknown")
            classification = classify_frame(
                shot_type,
                subject_is_character=primary in actor_ids,
                height_fraction=height,
                area_fraction=area,
            )
            shot_record = {
                "act": act,
                "shot_index": shot_index,
                "shot_id": shot.get("id"),
                "shot_key": shot_key,
                "beat_id": shot.get("beat_id"),
                "shot_type": shot_type,
                "shot_intent": shot.get("shot_intent"),
                "description": shot.get("description"),
                "start_frame": start,
                "frames": frames,
                "duration_s": _round(frames / fps),
                "primary_subject": primary,
                "secondary_subject": shot.get("secondary_subject"),
                "classification": classification,
                "subject_occupancy": occ,
                "sample_frames": sample_positions,
                "equipment_console_candidate": _is_equipment_shot(shot, actor_ids),
            }
            act_shots.append(shot_record)
            shots_all.append(shot_record)
        duration_by_act[act] = shot_duration_stats(
            [float(item["duration_s"]) for item in act_shots]
        )

        for window in motion_windows:
            requested.update(window["sample_frames"])

        problem_requests: dict[int, set[str]] = defaultdict(set)
        for check in qc_report.get("checks") or []:
            if not isinstance(check, dict) or str(check.get("status")) == "PASS":
                continue
            issue_frames = sorted(
                {
                    int(issue["frame"])
                    for issue in check.get("issues") or []
                    if isinstance(issue, dict) and _safe_int(issue.get("frame")) is not None
                }
            )
            for frame in (issue_frames[:1] + issue_frames[-1:]):
                problem_requests[frame].add(f"QC-{str(check.get('status')).upper()}")
        for measure in measures:
            if measure["head_clipped"]:
                problem_requests[int(measure["frame"])].add("HEAD-CROP")
                break
        for measure in measures:
            if measure["feet_clipped"]:
                problem_requests[int(measure["frame"])].add("FEET-CROP")
                break
        if act == "act2_medlab":
            for handoff in result.get("handoffs") or []:
                if isinstance(handoff, dict) and _safe_int(handoff.get("frame")) is not None:
                    problem_requests[int(handoff["frame"])].add("MEDLAB-HANDOFF")
        requested.update(problem_requests)

        video_path = act_dir / f"{act}.mp4"
        assets, video_info = _extract_requested_assets(video_path, requested)
        assets_by_act[act] = assets
        video_info["path"] = f"{act}/{act}.mp4"
        video_by_act[act] = video_info

        act_frame_records: list[dict[str, Any]] = []
        class_counter: Counter[str] = Counter()
        for shot_record in act_shots:
            shot_index = int(shot_record["shot_index"])
            for position in ("start", "middle", "end"):
                frame = int(shot_record["sample_frames"][position])
                asset = assets.get(frame)
                if asset is None:
                    continue
                measure = measure_by_frame.get(frame)
                height = measure.get("height_fraction") if measure else (
                    shot_record["subject_occupancy"]["bbox_height_fraction"]["mean"]
                )
                area = measure.get("area_fraction") if measure else (
                    shot_record["subject_occupancy"]["bbox_area_fraction"]["mean"]
                )
                classification = classify_frame(
                    shot_record["shot_type"],
                    subject_is_character=shot_record["primary_subject"] in actor_ids,
                    height_fraction=height,
                    area_fraction=area,
                )
                class_counter[classification] += 1
                tags: list[str] = []
                if classification == "character_closeup":
                    tags.append("CLOSEUP")
                if act == "act2_medlab":
                    tags.append("MEDLAB")
                frame_status = qc_frames.get(frame, "PASS")
                if frame_status != "PASS":
                    tags.append(f"QC-{frame_status}")
                record = {
                    "sample_id": f"{act}:{shot_index}:{position}",
                    "act": act,
                    "frame": frame,
                    "timestamp_s": _round(frame / fps),
                    "position": position,
                    "shot_index": shot_index,
                    "shot_id": shot_record["shot_id"],
                    "shot_key": shot_record["shot_key"],
                    "shot_type": shot_record["shot_type"],
                    "classification": classification,
                    "subject_height_fraction": _round(height),
                    "subject_area_fraction": _round(area),
                    "act_qc_status": qc_summary["status"],
                    "frame_qc_status": frame_status,
                    "exposure_status": _exposure_status(asset["exposure"]),
                    "exposure": asset["exposure"],
                    "dhash": asset["dhash"],
                    "ahash": asset["ahash"],
                    "_dhash_int": asset["_dhash_int"],
                    "_ahash_int": asset["_ahash_int"],
                    "_thumb": asset["_thumb"],
                    "highlight_tags": tags,
                    "equipment_console_candidate": shot_record[
                        "equipment_console_candidate"
                    ],
                }
                act_frame_records.append(record)
                frame_records.append(record)
        classification_by_act[act] = class_counter
        exposure_by_act[act] = _aggregate_exposure(act_frame_records)

        for window in motion_windows:
            window["_thumbs"] = [
                assets[frame]["_thumb"]
                for frame in window["sample_frames"]
                if frame in assets
            ]

        for frame, tags in sorted(problem_requests.items()):
            asset = assets.get(frame)
            shot = _shot_at(shots, frame)
            if asset is None or shot is None:
                continue
            shot_index = shots.index(shot)
            shot_record = act_shots[shot_index]
            problem_records.append(
                _make_problem_record(
                    act=act,
                    frame=frame,
                    shot=shot,
                    shot_index=shot_index,
                    fps=fps,
                    asset=asset,
                    classification=shot_record["classification"],
                    act_status=qc_summary["status"],
                    frame_status=qc_frames.get(frame, "PASS"),
                    tags=sorted(tags),
                )
            )

    duration_overall = shot_duration_stats(
        [float(item["duration_s"]) for item in shots_all]
    )
    exposure_overall = _aggregate_exposure(frame_records)
    occupancy_overall = _occupancy_stats(occupancy_measures_all)
    classification_overall: Counter[str] = Counter()
    for counter in classification_by_act.values():
        classification_overall.update(counter)

    frame_pairs, frame_pair_total = detect_duplicate_pairs(
        frame_records,
        dhash_threshold=dhash_threshold,
        ahash_threshold=ahash_threshold,
        pair_limit=750,
    )
    cross_frame_pairs, cross_frame_total = detect_duplicate_pairs(
        frame_records,
        dhash_threshold=dhash_threshold,
        ahash_threshold=ahash_threshold,
        cross_shot_only=True,
        pair_limit=750,
    )
    representative_records = [
        record for record in frame_records if record.get("position") == "middle"
    ]
    shot_pairs, shot_pair_total = detect_duplicate_pairs(
        representative_records,
        dhash_threshold=dhash_threshold,
        ahash_threshold=ahash_threshold,
        cross_shot_only=True,
        pair_limit=750,
    )
    equipment_records = [
        record
        for record in representative_records
        if record.get("equipment_console_candidate")
    ]
    equipment_pairs, equipment_pair_total = detect_duplicate_pairs(
        equipment_records,
        dhash_threshold=dhash_threshold,
        ahash_threshold=ahash_threshold,
        cross_shot_only=True,
        pair_limit=750,
    )
    equipment_groups = _duplicate_groups(equipment_pairs)
    repeated_equipment_ids = {
        identifier for group in equipment_groups for identifier in group
    }
    repeated_equipment_shots = {
        record["shot_key"]
        for record in equipment_records
        if _record_id(record) in repeated_equipment_ids
    }
    for record in frame_records:
        if record["shot_key"] in repeated_equipment_shots:
            record.setdefault("highlight_tags", []).append("REPEAT-EQUIP")

    existing_problem_keys = {(item["act"], item["frame"]) for item in problem_records}
    for record in equipment_records:
        if record["shot_key"] not in repeated_equipment_shots:
            continue
        key = (record["act"], record["frame"])
        if key in existing_problem_keys:
            continue
        clone = dict(record)
        clone["sample_id"] = f"{record['act']}:repeat:{record['frame']}"
        clone["position"] = "problem"
        clone["highlight_tags"] = ["REPEAT-EQUIP"]
        problem_records.append(clone)
        existing_problem_keys.add(key)

    closeup_examples = [
        record
        for record in frame_records
        if record["classification"] == "character_closeup"
        and record["position"] == "middle"
    ]
    for record in closeup_examples[:4]:
        key = (record["act"], record["frame"])
        if key in existing_problem_keys:
            continue
        clone = dict(record)
        clone["sample_id"] = f"{record['act']}:closeup:{record['frame']}"
        clone["position"] = "problem"
        clone["highlight_tags"] = ["CLOSEUP"]
        problem_records.append(clone)
        existing_problem_keys.add(key)

    contact_info = build_contact_sheet(
        output_dir / OUTPUT_NAMES["contact"],
        frame_records,
        problem_records,
        motion_windows_all,
        max_motion_strips=max_motion_strips,
    )

    migration_text, migration_inventory = build_migration_plan(worker_root, cf_root)
    (output_dir / OUTPUT_NAMES["migration"]).write_text(
        migration_text, encoding="utf-8", newline="\n"
    )

    joined_episode = _episode_join_metrics(
        baseline_dir, video_by_act, qc_by_act
    )
    status_counts = Counter(item["status"] for item in qc_by_act.values())
    interaction_head_crops = {
        act: int(interaction_by_act[act].get("head_cropped_frames") or 0)
        for act in ACTS
    }
    metrics: dict[str, Any] = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline": {
            "root": baseline_dir.as_posix(),
            "acts": list(ACTS),
            "pipeline_report": pipeline_report,
            "parsed_json_file_count": len(parsed_files),
            "parsed_files": parsed_files,
            "decoder": "opencv-python",
            "opencv_version": cv2.__version__,
            "ffmpeg_available": resolve_ffmpeg(),
            "python_version": sys.version.split()[0],
        },
        "shot_duration": {
            "overall": duration_overall,
            "by_act": duration_by_act,
        },
        "shots": _public(shots_all),
        "frame_classification": {
            "rules": {
                "character_closeup": (
                    "character subject and close-up/reaction intent, bbox height >= 0.48, "
                    "or bbox area >= 0.12"
                ),
                "scene_wide": (
                    "wide/establishing intent, or non-insert bbox height <= 0.32 "
                    "and area <= 0.045"
                ),
                "medium_or_other": "all remaining frames, including equipment inserts",
            },
            "overall": dict(classification_overall),
            "by_act": {
                act: dict(classification_by_act[act]) for act in ACTS
            },
            "samples": _public(frame_records),
        },
        "duplicate_detection": {
            "algorithm": "64-bit dHash + 64-bit aHash; both thresholds must pass",
            "thresholds": {
                "dhash": dhash_threshold,
                "ahash": ahash_threshold,
            },
            "sampled_frame_count": len(frame_records),
            "shot_representative_count": len(representative_records),
            "near_duplicate_frame_pair_count": frame_pair_total,
            "cross_shot_frame_pair_count": cross_frame_total,
            "near_duplicate_shot_pair_count": shot_pair_total,
            "exact_frame_hash_pair_count": sum(
                pair["exact_hash_match"] for pair in frame_pairs
            ),
            "frame_pairs_reported": len(frame_pairs),
            "frame_pairs": frame_pairs,
            "cross_shot_frame_pairs": cross_frame_pairs,
            "shot_pairs": shot_pairs,
            "shot_groups": _duplicate_groups(shot_pairs),
            "equipment_console_shots": {
                "candidate_count": len(equipment_records),
                "candidate_shots": [record["shot_key"] for record in equipment_records],
                "near_duplicate_pair_count": equipment_pair_total,
                "repeated_candidate_count": len(repeated_equipment_shots),
                "repeated_shots": sorted(repeated_equipment_shots),
                "pairs": equipment_pairs,
                "groups": equipment_groups,
            },
        },
        "exposure": {
            "definitions": {
                "luma": "Rec.709 RGB luma, 0..255",
                "blown_highlight": "luma > 245",
                "crushed_black": "luma < 10",
                "saturation": "HSV saturation, 0..1",
            },
            "overall": exposure_overall,
            "by_act": exposure_by_act,
            "by_shot": {
                shot["shot_key"]: _aggregate_exposure(
                    [
                        record
                        for record in frame_records
                        if record["shot_key"] == shot["shot_key"]
                    ]
                )
                for shot in shots_all
            },
        },
        "subject_occupancy": {
            "coordinate_system": (
                "Actor bbox_ndc intersected with visible [-1,1] x [-1,1]; "
                "fractions normalized to frame width/height."
            ),
            "overall": occupancy_overall,
            "by_act": occupancy_by_act,
            "by_shot": occupancy_by_shot,
            "interaction_reported_head_cropped_frames": interaction_head_crops,
        },
        "render_performance": {
            "overall": _overall_performance(performance_by_act),
            "by_act": performance_by_act,
        },
        "existing_qc": {
            "status_counts": dict(status_counts),
            "by_act": qc_by_act,
            "joined_episode": joined_episode,
        },
        "interaction_audit": {
            "by_act": interaction_by_act,
        },
        "motion_strips": {
            "detected_window_count": len(motion_windows_all),
            "counts_by_kind": dict(
                Counter(window["kind"] for window in motion_windows_all)
            ),
            "windows": _public(motion_windows_all),
        },
        "videos": {
            "acts": video_by_act,
            "episode_demo": joined_episode,
        },
        "contact_sheet": contact_info,
        "migration_inventory": {
            key: value
            for key, value in migration_inventory.items()
            if key != "modules"
        },
    }

    metrics_path = output_dir / OUTPUT_NAMES["metrics"]
    metrics_path.write_text(
        json.dumps(_public(metrics), ensure_ascii=False, indent=2, allow_nan=False)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    audit_text = build_audit_markdown(metrics)
    (output_dir / OUTPUT_NAMES["audit"]).write_text(
        audit_text, encoding="utf-8", newline="\n"
    )
    return metrics


def _summary_lines(metrics: dict[str, Any], output_dir: Path) -> list[str]:
    shots = metrics["shot_duration"]["overall"]
    qc = metrics["existing_qc"]
    duplicate = metrics["duplicate_detection"]
    occupancy = metrics["subject_occupancy"]["overall"]
    return [
        (
            f"Audited {shots['count']} shots / {shots['total_s']:.2f}s: "
            f"mean {shots['mean_s']:.2f}s, median {shots['median_s']:.2f}s."
        ),
        (
            "QC acts: "
            + ", ".join(
                f"{act}={qc['by_act'][act]['status']}" for act in ACTS
            )
            + f"; joined failed acts={','.join(qc['joined_episode']['joined_failed_acts']) or 'none'}."
        ),
        (
            f"Near-duplicate shot pairs={duplicate['near_duplicate_shot_pair_count']}; "
            f"repeated equipment shots="
            f"{duplicate['equipment_console_shots']['repeated_candidate_count']}; "
            f"bbox head/feet clips={occupancy['clipped_head_frames']}/"
            f"{occupancy['clipped_feet_frames']}."
        ),
        "Generated: " + ", ".join(
            str((output_dir / filename).as_posix())
            for filename in OUTPUT_NAMES.values()
        ),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--worker-root", type=Path, default=ROOT)
    parser.add_argument("--cf-root", type=Path, default=DEFAULT_CF_ROOT)
    parser.add_argument("--dhash-threshold", type=int, default=8)
    parser.add_argument("--ahash-threshold", type=int, default=10)
    parser.add_argument("--max-motion-strips", type=int, default=24)
    args = parser.parse_args(argv)
    try:
        metrics = run_audit(
            args.baseline_dir,
            args.output_dir,
            worker_root=args.worker_root,
            cf_root=args.cf_root,
            dhash_threshold=max(0, args.dhash_threshold),
            ahash_threshold=max(0, args.ahash_threshold),
            max_motion_strips=max(0, args.max_motion_strips),
        )
    except AuditError as exc:
        print(f"baseline audit failed: {exc}", file=sys.stderr)
        return 1
    for line in _summary_lines(metrics, Path(args.output_dir).resolve()):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
