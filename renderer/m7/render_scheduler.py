#!/usr/bin/env python3
"""Per-shot render scheduler for a compiled stage or render plan.

A finished episode is one quality tier from ``configs/render_profiles/cinematic.json``.
Shots are tasks ``shot_001`` .. ``shot_N`` with a deterministic seed, the tier's
fixed fps, and a half-open frame range ``[start_frame, end_frame)``. Checkpoint
state lives in ``<out_dir>/render_state.json``. A resume skips a shot only when
that record is ``completed`` and the video bytes still match ``sha256``.

Godot is launched once per pending shot through a ``ThreadPoolExecutor``.
Finished shots are joined with the ffmpeg binary from ``imageio_ffmpeg``.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
PROFILE_PATH = ROOT / "configs" / "render_profiles" / "cinematic.json"
STATE_NAME = "render_state.json"
QUIT_AFTER_PADDING = 120
SEED_MAX = 2_147_483_647
DEFAULT_POSITION_TOLERANCE_M = 0.05
POSITION_EPSILON_M = 1e-6

# Same console binary tools/render_episode3d.py uses when GODOT_BIN is unset.
DEFAULT_GODOT_BIN = Path(
    r"C:\Users\Hero1\AppData\Local\Microsoft\WinGet\Packages"
    r"\GodotEngine.GodotEngine_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\godot_console.exe"
)

_TIER_SPEC = {
    "PREVIEW": (640, 360, 15),
    "STANDARD": (1280, 720, 24),
    "HIGH": (1920, 1080, 24),
}


class TierMismatchError(ValueError):
    """Raised when a finished episode would mix quality tiers."""

    def __init__(self, message: str, tiers: Sequence[str] | None = None) -> None:
        super().__init__(message)
        self.tiers = list(tiers or [])


class RenderFailedError(RuntimeError):
    """One or more shots failed. Completed shots stay in the checkpoint."""

    def __init__(self, failed_ids: Sequence[str], state_path: Path) -> None:
        self.failed_ids = list(failed_ids)
        self.state_path = Path(state_path)
        joined = ", ".join(self.failed_ids) or "(none)"
        super().__init__(f"shot render failed: {joined}; state kept at {self.state_path}")


def _load_quality_tiers(path: Path = PROFILE_PATH) -> dict[str, dict[str, Any]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    raw = document.get("quality_tiers")
    if not isinstance(raw, dict):
        raise RuntimeError(f"{path} has no quality_tiers object")
    if set(raw) != set(_TIER_SPEC):
        raise RuntimeError(
            f"{path} tiers {sorted(raw)} do not match {sorted(_TIER_SPEC)}"
        )
    tiers: dict[str, dict[str, Any]] = {}
    for name, expected in _TIER_SPEC.items():
        spec = raw[name]
        actual = (int(spec["width"]), int(spec["height"]), int(spec["fps"]))
        if actual != expected:
            raise RuntimeError(f"{name} is {actual}, profile requires {expected}")
        tiers[name] = {
            "width": expected[0],
            "height": expected[1],
            "fps": expected[2],
            "shadows": str(spec.get("shadows") or ""),
        }
    return tiers


QUALITY_TIERS = _load_quality_tiers()


@dataclass
class ShotTask:
    """One shot render. ``end_frame`` is exclusive."""

    task_id: str
    shot_id: str
    index: int
    seed: int
    fps: int
    start_frame: int
    end_frame: int
    tier: str
    width: int
    height: int
    scene_id: str
    shadows: str
    source_shot: dict[str, Any]

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "shot_id": self.shot_id,
            "index": self.index,
            "seed": self.seed,
            "fps": self.fps,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "frame_count": self.frame_count,
            "tier": self.tier,
            "width": self.width,
            "height": self.height,
            "scene_id": self.scene_id,
            "shadows": self.shadows,
        }


@dataclass
class ShotWorkspace:
    out_dir: Path
    shot_dir: Path
    stage_path: Path
    video_path: Path


def load_document(path: Path) -> dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return document


def episode_id_of(document: Mapping[str, Any]) -> str:
    for key in ("episode_id", "title"):
        value = document.get(key)
        if value:
            return str(value)
    meta = document.get("meta")
    if isinstance(meta, dict) and meta.get("story"):
        return str(meta["story"])
    return "episode"


def _normalize_seed(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} seed must be an integer, got {value!r}")
    if value < 0 or value > SEED_MAX:
        raise ValueError(f"{label} seed {value} is outside 0..{SEED_MAX}")
    return value


def _episode_seed(document: Mapping[str, Any]) -> int:
    if document.get("seed") is not None:
        return _normalize_seed(document.get("seed"), "episode")
    digest = hashlib.sha256(episode_id_of(document).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & SEED_MAX


def _shot_identity(shot: Mapping[str, Any], fallback_index: int) -> str:
    for key in ("shot_id", "id"):
        value = shot.get(key)
        if value:
            return str(value)
    return f"shot_{fallback_index:03d}"


def _tier_name(shot: Mapping[str, Any], document: Mapping[str, Any], override: str | None) -> str:
    if override:
        name = str(override).strip().upper()
    elif shot.get("render_tier"):
        name = str(shot["render_tier"]).strip().upper()
    elif document.get("render_tier"):
        name = str(document["render_tier"]).strip().upper()
    else:
        width = int(document.get("width") or 0)
        height = int(document.get("height") or 0)
        fps = int(document.get("fixed_fps") or document.get("fps") or 0)
        matches = [
            candidate
            for candidate, spec in QUALITY_TIERS.items()
            if spec["width"] == width and spec["height"] == height and spec["fps"] == fps
        ]
        if len(matches) != 1:
            raise ValueError(
                f"resolution {width}x{height}@{fps} does not match one quality tier"
            )
        name = matches[0]
    if name not in QUALITY_TIERS:
        known = ", ".join(QUALITY_TIERS)
        raise ValueError(f"unknown quality tier {name!r}; expected one of {known}")
    return name


def _ordered_shots(shots: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    indexed = list(enumerate(shots))
    if any("order" in shot for shot in shots):
        indexed.sort(key=lambda pair: (int(pair[1].get("order", 0)), pair[0]))
    elif any("start_frame" in shot or "from" in shot for shot in shots):
        def frame_key(pair: tuple[int, Mapping[str, Any]]) -> tuple[int, int]:
            shot = pair[1]
            if "start_frame" in shot:
                return int(shot["start_frame"]), pair[0]
            if "from" in shot:
                return int(shot["from"]), pair[0]
            return pair[0], pair[0]

        indexed.sort(key=frame_key)
    return [shot for _, shot in indexed]


def _uses_durations(shots: Sequence[Mapping[str, Any]]) -> bool:
    duration_based = 0
    frame_based = 0
    for shot in shots:
        has_frames = "frames" in shot or ("start_frame" in shot and "end_frame" in shot)
        has_duration = "duration" in shot and not has_frames
        if has_frames:
            frame_based += 1
        elif has_duration:
            duration_based += 1
        else:
            raise ValueError("every shot needs frames or a duration")
    if duration_based and frame_based:
        raise ValueError("shots mix duration and explicit frame ranges")
    return duration_based > 0


def frame_count_for_duration(duration: object, fps: int) -> int:
    """Match ``renderer.timeline_common.frame``: ``round(seconds * fps)``, at least 1.

    Render-plan durations are capped at 90 seconds by the render-plan schema.
    """
    try:
        seconds = float(duration)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"shot duration must be a number, got {duration!r}") from exc
    if seconds <= 0 or seconds > 90:
        raise ValueError(f"shot duration must be within (0, 90] seconds, got {seconds}")
    frames = round(seconds * int(fps))
    if frames < 1:
        raise ValueError(f"duration {seconds}s at {fps} fps produces no frames")
    return int(frames)


def _explicit_range(shot: Mapping[str, Any], shot_id: str) -> tuple[int, int]:
    """Return a half-open ``[start, end)`` range.

    ``start_frame`` / ``end_frame`` on an input shot are already half-open.
    Stage shots store ``from`` plus ``frames``, so the end is ``from + frames``.
    """
    if "start_frame" in shot and "end_frame" in shot:
        start = int(shot["start_frame"])
        end = int(shot["end_frame"])
    elif "from" in shot and "frames" in shot:
        start = int(shot["from"])
        end = start + int(shot["frames"])
    else:
        raise ValueError(f"shot {shot_id} has no frame range")
    if end <= start:
        raise ValueError(f"shot {shot_id} has an empty frame range [{start}, {end})")
    return start, end


def split_document(document: Mapping[str, Any], *, tier: str | None = None) -> list[ShotTask]:
    """Split a stage3d document or a render plan into deterministic shot tasks."""
    shots = document.get("shots")
    if not isinstance(shots, list) or not shots:
        raise ValueError("document needs a non-empty shots array")
    if any(not isinstance(shot, Mapping) for shot in shots):
        raise ValueError("every shot must be an object")
    ordered = _ordered_shots(shots)  # type: ignore[arg-type]
    duration_based = _uses_durations(ordered)
    episode_seed = _episode_seed(document)
    selected = [
        (_shot_identity(shot, index), shot, _tier_name(shot, document, tier))
        for index, shot in enumerate(ordered, start=1)
    ]
    tier_names = {name for _, _, name in selected}
    document_fps = document.get("fixed_fps", document.get("fps"))
    if len(tier_names) == 1 and document_fps is not None:
        only = next(iter(tier_names))
        required = QUALITY_TIERS[only]["fps"]
        if int(document_fps) != required:
            raise ValueError(f"{only} requires {required} fps, document has {document_fps}")

    ranges: list[tuple[int, int]] = []
    if duration_based:
        cursor = 0
        for _shot_id, shot, name in selected:
            frames = frame_count_for_duration(shot.get("duration"), QUALITY_TIERS[name]["fps"])
            ranges.append((cursor, cursor + frames))
            cursor += frames
    else:
        for shot_id, shot, _name in selected:
            ranges.append(_explicit_range(shot, shot_id))

    tasks: list[ShotTask] = []
    for index, ((shot_id, shot, name), (start, end)) in enumerate(zip(selected, ranges), start=1):
        spec = QUALITY_TIERS[name]
        if shot.get("seed") is not None:
            seed = _normalize_seed(shot.get("seed"), shot_id)
        else:
            # Schema: a shot with no seed repeats the episode seed.
            seed = episode_seed
        scene = shot.get("scene_id") or shot.get("scene") or ""
        tasks.append(
            ShotTask(
                task_id=f"shot_{index:03d}",
                shot_id=shot_id,
                index=index,
                seed=seed,
                fps=int(spec["fps"]),
                start_frame=start,
                end_frame=end,
                tier=name,
                width=int(spec["width"]),
                height=int(spec["height"]),
                scene_id=str(scene),
                shadows=str(spec["shadows"]),
                source_shot=copy.deepcopy(dict(shot)),
            )
        )
    return tasks


def _task_tier(item: ShotTask | Mapping[str, Any]) -> tuple[str, int, int, int]:
    if isinstance(item, ShotTask):
        return item.tier, item.width, item.height, item.fps
    tier = str(item.get("tier") or item.get("render_tier") or "").strip().upper()
    width = int(item.get("width") or QUALITY_TIERS.get(tier, {}).get("width") or 0)
    height = int(item.get("height") or QUALITY_TIERS.get(tier, {}).get("height") or 0)
    fps = int(item.get("fps") or QUALITY_TIERS.get(tier, {}).get("fps") or 0)
    return tier, width, height, fps


def assert_single_tier(tasks: Sequence[ShotTask | Mapping[str, Any]]) -> str:
    """Return the only tier. Mixed tiers, fps, or resolutions cannot be assembled."""
    if not tasks:
        raise ValueError("an assembled episode needs at least one shot")
    signatures = {_task_tier(task) for task in tasks}
    tiers = sorted({signature[0] for signature in signatures})
    if len(signatures) != 1 or len(tiers) != 1 or tiers[0] not in QUALITY_TIERS:
        raise TierMismatchError(
            "a finished episode must use one quality tier; found "
            + ", ".join(signature[0] or "?" for signature in sorted(signatures)),
            tiers=tiers,
        )
    return tiers[0]


def _position_of(state: Mapping[str, Any]) -> list[float] | None:
    for key in ("position", "pos", "xyz", "pelvis"):
        value = state.get(key)
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            coords = [float(item) for item in value[:3]]
            if len(coords) == 2:
                coords.append(0.0)
            return coords
    return None


def _owner_of(state: Mapping[str, Any]) -> str:
    for key in ("owner", "held_by"):
        if key in state and state.get(key) is not None:
            return str(state.get(key) or "").strip()
    return ""


def _device_of(state: Mapping[str, Any]) -> str:
    value = state.get("device_state", state.get("state_device"))
    if value is None:
        return ""
    if isinstance(value, Mapping):
        return str(value.get("state") or value.get("device_state") or "").strip()
    return str(value).strip()


def _side_map(record: Mapping[str, Any], side: str, kind: str) -> Mapping[str, Any] | None:
    """Return the boundary map for ``side`` (``start`` or ``end``).

    ``None`` means this side was not captured. An explicit empty object was captured.
    A record that only has ``actors`` / ``props`` is one boundary sample, used for both sides.
    """
    specific = f"{side}_{kind}"
    if specific in record:
        value = record.get(specific) or {}
        if not isinstance(value, Mapping):
            raise ValueError(f"{specific} must be an object")
        return value
    flat_key = "actors" if kind == "actor_states" else "props"
    has_boundary_keys = any(
        key in record
        for key in (
            "start_actor_states",
            "end_actor_states",
            "start_prop_states",
            "end_prop_states",
            "start_device_states",
            "end_device_states",
        )
    )
    if not has_boundary_keys and flat_key in record:
        value = record.get(flat_key) or {}
        if not isinstance(value, Mapping):
            raise ValueError(f"{flat_key} must be an object")
        return value
    return None


def _device_map(record: Mapping[str, Any], side: str) -> Mapping[str, Any] | None:
    key = f"{side}_device_states"
    if key not in record:
        return None
    value = record.get(key) or {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{key} must be an object")
    return value


def verify_inter_shot_continuity(
    shot_states: Sequence[Mapping[str, Any]],
    *,
    tolerance: float = DEFAULT_POSITION_TOLERANCE_M,
) -> dict[str, Any]:
    """Compare actor positions, prop owners, and device states at each cut.

    Shot ``i`` is continuous with shot ``i + 1`` when the end state of ``i`` matches
    the start state of ``i + 1``. Positions must lie within ``tolerance`` meters.
    Ownership and device state must match exactly. A missing start capture is reported
    and does not count as a passed check.
    """
    if tolerance < 0:
        raise ValueError("tolerance must be >= 0")
    boundaries: list[dict[str, Any]] = []
    for previous, nxt in zip(shot_states, shot_states[1:]):
        from_id = str(previous.get("shot_id") or previous.get("task_id") or "")
        to_id = str(nxt.get("shot_id") or nxt.get("task_id") or "")
        end_actors = _side_map(previous, "end", "actor_states")
        start_actors = _side_map(nxt, "start", "actor_states")
        end_props = _side_map(previous, "end", "prop_states")
        start_props = _side_map(nxt, "start", "prop_states")
        end_devices = _device_map(previous, "end")
        start_devices = _device_map(nxt, "start")
        issues: list[dict[str, Any]] = []
        compared = True
        reason = ""
        if end_actors is None or start_actors is None or end_props is None or start_props is None:
            compared = False
            reason = "shot boundary is missing a start or end state"
        else:
            actor_ids = sorted(set(end_actors) | set(start_actors))
            for actor_id in actor_ids:
                if actor_id not in end_actors or actor_id not in start_actors:
                    issues.append({
                        "kind": "actor_missing",
                        "actor_id": actor_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "expected": actor_id in end_actors,
                        "actual": actor_id in start_actors,
                    })
                    continue
                end_state = end_actors[actor_id]
                start_state = start_actors[actor_id]
                if not isinstance(end_state, Mapping) or not isinstance(start_state, Mapping):
                    issues.append({
                        "kind": "actor_position",
                        "actor_id": actor_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "reason": "actor state must be an object",
                    })
                    continue
                end_pos = _position_of(end_state)
                start_pos = _position_of(start_state)
                if end_pos is None or start_pos is None:
                    issues.append({
                        "kind": "actor_position",
                        "actor_id": actor_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "reason": "missing position",
                        "tolerance": tolerance,
                    })
                    continue
                distance = _distance(end_pos, start_pos)
                if distance - float(tolerance) > POSITION_EPSILON_M:
                    issues.append({
                        "kind": "actor_position",
                        "actor_id": actor_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "distance": round(distance, 6),
                        "tolerance": float(tolerance),
                        "expected": end_pos,
                        "actual": start_pos,
                    })
            prop_ids = sorted(set(end_props) | set(start_props))
            for prop_id in prop_ids:
                end_state = end_props.get(prop_id) if isinstance(end_props.get(prop_id), Mapping) else {}
                start_state = start_props.get(prop_id) if isinstance(start_props.get(prop_id), Mapping) else {}
                if prop_id not in end_props or prop_id not in start_props:
                    end_state = end_state if prop_id in end_props else {}
                    start_state = start_state if prop_id in start_props else {}
                expected_owner = _owner_of(end_state) if prop_id in end_props else ""
                actual_owner = _owner_of(start_state) if prop_id in start_props else ""
                if expected_owner != actual_owner or prop_id not in end_props or prop_id not in start_props:
                    issues.append({
                        "kind": "prop_ownership",
                        "prop_id": prop_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "expected": expected_owner,
                        "actual": actual_owner,
                    })
                expected_device = _device_of(end_state) if prop_id in end_props else ""
                actual_device = _device_of(start_state) if prop_id in start_props else ""
                if expected_device != actual_device:
                    issues.append({
                        "kind": "device_state",
                        "prop_id": prop_id,
                        "from_shot": from_id,
                        "to_shot": to_id,
                        "expected": expected_device,
                        "actual": actual_device,
                    })
            if end_devices is not None or start_devices is not None:
                left = end_devices or {}
                right = start_devices or {}
                for device_id in sorted(set(left) | set(right)):
                    expected = _plain_device(left.get(device_id))
                    actual = _plain_device(right.get(device_id))
                    if expected != actual:
                        issues.append({
                            "kind": "device_state",
                            "prop_id": device_id,
                            "from_shot": from_id,
                            "to_shot": to_id,
                            "expected": expected,
                            "actual": actual,
                        })
        boundaries.append({
            "from_shot": from_id,
            "to_shot": to_id,
            "ok": compared and not issues,
            "checked": compared,
            "reason": reason,
            "issues": issues,
        })
    checked_rows = [row for row in boundaries if row["checked"]]
    return {
        "ok": all(row["ok"] for row in checked_rows) if checked_rows else not boundaries,
        "checked": bool(checked_rows) and len(checked_rows) == len(boundaries),
        "tolerance": float(tolerance),
        "boundaries": boundaries,
    }


def _plain_device(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        return str(value.get("state") or value.get("device_state") or "").strip()
    return str(value).strip()


def _distance(left: Sequence[float], right: Sequence[float]) -> float:
    return sum((float(a) - float(b)) ** 2 for a, b in zip(left, right)) ** 0.5


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f"{path.name}.tmp"
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def shot_checkpoint_valid(record: Mapping[str, Any] | None, task: ShotTask) -> bool:
    """A completed shot is reusable only when its video still matches the checksum."""
    if not isinstance(record, dict):
        return False
    if record.get("status") != "completed":
        return False
    required = (
        "attempts",
        "elapsed_sec",
        "video_path",
        "sha256",
        "end_actor_states",
        "end_prop_states",
    )
    if any(key not in record for key in required):
        return False
    try:
        if int(record.get("start_frame", -1)) != task.start_frame:
            return False
        if int(record.get("end_frame", -1)) != task.end_frame:
            return False
        if int(record.get("seed", -1)) != task.seed:
            return False
        if int(record.get("fps", -1)) != task.fps:
            return False
        if int(record.get("attempts") or 0) < 1:
            return False
        elapsed = float(record.get("elapsed_sec"))
    except (TypeError, ValueError):
        return False
    if elapsed < 0 or elapsed != elapsed:
        return False
    if str(record.get("tier") or "") != task.tier:
        return False
    if not isinstance(record.get("end_actor_states"), dict):
        return False
    if not isinstance(record.get("end_prop_states"), dict):
        return False
    digest = str(record.get("sha256") or "")
    video = Path(str(record.get("video_path") or ""))
    if len(digest) != 64 or not video.is_file():
        return False
    return sha256_file(video) == digest


def _clip_span(start: int, end: int, window_start: int, window_end: int) -> tuple[int, int] | None:
    lo = max(int(start), int(window_start))
    hi = min(int(end), int(window_end))
    if hi <= lo:
        return None
    return lo - int(window_start), hi - int(window_start)


def _rebase_rows(rows: Sequence[Any], window_start: int, window_end: int) -> list[Any]:
    kept: list[Any] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if "from" not in row:
            continue
        start = int(row["from"])
        if "to" in row:
            end = int(row["to"])
        else:
            end = start + int(row.get("frames") or 0)
        clipped = _clip_span(start, end, window_start, window_end)
        if clipped is None:
            continue
        copied = dict(row)
        copied["from"], copied["to"] = clipped
        if "frames" in copied:
            copied["frames"] = clipped[1] - clipped[0]
        kept.append(copied)
    return kept


def _rebase_entity_map(entities: Any, window_start: int, window_end: int) -> None:
    if not isinstance(entities, dict):
        return
    for spec in entities.values():
        if not isinstance(spec, dict):
            continue
        for key in ("moves", "owners", "timeline"):
            rows = spec.get(key)
            if isinstance(rows, list):
                spec[key] = _rebase_rows(rows, window_start, window_end)


def _rebase_audio(
    tracks: Sequence[Any],
    window_start: int,
    window_end: int,
    source_fps: int,
    dest_fps: int,
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for track in tracks:
        if not isinstance(track, Mapping):
            continue
        start_frame = round(float(track.get("start_ms") or 0) / 1000.0 * source_fps)
        copied = dict(track)
        if bool(track.get("loop")) and start_frame <= window_start:
            copied["start_ms"] = 0
            kept.append(copied)
            continue
        if window_start <= start_frame < window_end:
            local = start_frame - window_start
            copied["start_ms"] = int(round(local / dest_fps * 1000.0))
            kept.append(copied)
    return kept


def is_stage_document(document: Mapping[str, Any]) -> bool:
    if document.get("renderer") == "godot3d":
        return True
    shots = document.get("shots")
    return isinstance(shots, list) and any(isinstance(shot, Mapping) and "frames" in shot for shot in shots)


def slice_stage_for_shot(stage: Mapping[str, Any], task: ShotTask) -> dict[str, Any]:
    """Copy one shot onto a local clock ``[0, frame_count)`` without touching shot-local cameras."""
    sliced = copy.deepcopy(dict(stage))
    start, end = task.start_frame, task.end_frame
    span = end - start
    sliced["width"] = task.width
    sliced["height"] = task.height
    sliced["fps"] = task.fps
    sliced["total_frames"] = span
    sliced["seed"] = task.seed
    sliced["render_tier"] = task.tier
    kept: dict[str, Any] | None = None
    for shot in sliced.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        identity = str(shot.get("id") or shot.get("shot_id") or "")
        if identity == task.shot_id:
            kept = shot
            break
    if kept is None:
        kept = copy.deepcopy(task.source_shot)
    kept["from"] = 0
    kept["frames"] = span
    kept.pop("start_frame", None)
    kept.pop("end_frame", None)
    sliced["shots"] = [kept]
    for key in ("captions", "speech", "intentional_holds"):
        rows = sliced.get(key)
        if isinstance(rows, list):
            sliced[key] = _rebase_rows(rows, start, end)
    source_fps = int(stage.get("fps") or task.fps)
    audio = sliced.get("audio")
    if isinstance(audio, list):
        sliced["audio"] = _rebase_audio(audio, start, end, source_fps, task.fps)
    _rebase_entity_map(sliced.get("actors"), start, end)
    _rebase_entity_map(sliced.get("props"), start, end)
    rover = sliced.get("rover")
    if isinstance(rover, dict):
        for key in ("moves", "owners", "timeline"):
            rows = rover.get(key)
            if isinstance(rows, list):
                rover[key] = _rebase_rows(rows, start, end)
    return sliced


def materialize_shot_input(document: Mapping[str, Any], task: ShotTask, shot_dir: Path) -> Path:
    shot_dir.mkdir(parents=True, exist_ok=True)
    if is_stage_document(document):
        path = shot_dir / "stage3d.json"
        payload = slice_stage_for_shot(document, task)
    else:
        path = shot_dir / "shot_task.json"
        payload = {
            "task": task.to_dict(),
            "shot": task.source_shot,
            "episode_id": episode_id_of(document),
        }
    _atomic_write_json(path, payload)
    return path


def find_godot(explicit: Path | None = None) -> Path | None:
    try:
        return resolve_godot(explicit)
    except FileNotFoundError:
        return None


def resolve_godot(explicit: Path | None = None) -> Path:
    if explicit is not None:
        path = Path(explicit)
    else:
        override = os.environ.get("GODOT_BIN", "").strip()
        path = Path(override) if override else DEFAULT_GODOT_BIN
    if not path.is_file():
        raise FileNotFoundError(f"Godot console executable not found: {path}")
    return path


def godot_argv(
    godot: Path,
    *,
    fps: int,
    frame_count: int,
    movie: Path,
    width: int,
    height: int,
) -> list[str]:
    """Match the per-episode flags in ``tools/render_episode3d.py`` for one shot."""
    return [
        str(godot),
        "--path", "godot3d",
        "--rendering-method", "gl_compatibility",
        "--rendering-driver", "opengl3",
        "--audio-driver", "Dummy",
        "--resolution", f"{int(width)}x{int(height)}",
        "--fixed-fps", str(int(fps)),
        "--disable-vsync",
        "--quit-after", str(int(frame_count) + QUIT_AFTER_PADDING),
        "--write-movie", str(movie),
        "res://player/main.tscn",
    ]


def build_godot_command(godot: Path, task: ShotTask, movie: Path) -> list[str]:
    return godot_argv(
        godot,
        fps=task.fps,
        frame_count=task.frame_count,
        movie=movie,
        width=task.width,
        height=task.height,
    )


def _stage_env(shot_dir: Path, stage_path: Path, task: ShotTask) -> dict[str, str]:
    env = os.environ.copy()
    env["STAGE_JSON"] = stage_path.resolve().as_posix()
    env["STAGE_RESULT_JSON"] = (shot_dir / "stage-result.json").resolve().as_posix()
    env["STAGE_TELEMETRY_JSON"] = (shot_dir / "qc_telemetry.json").resolve().as_posix()
    env["STAGE_SEED"] = str(task.seed)
    env["STAGE_SHOT_ID"] = task.task_id
    font = Path("C:/Windows/Fonts/msyh.ttc")
    if font.is_file():
        env["STAGE_CJK_FONT"] = font.as_posix()
    return env


def _read_json_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def end_states_from_telemetry(telemetry: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Read the first and last telemetry frames into start/end actor and prop states.

    Actor position prefers an explicit position and otherwise uses the pelvis sample
    written by ``character3d.gd``. Prop owner and ``device_state`` come from the
    prop snapshot ``main.gd`` already records.
    """
    frames = telemetry.get("frames")
    if not isinstance(frames, list) or not frames:
        return {}, {}, {}, {}
    first = frames[0] if isinstance(frames[0], Mapping) else {}
    last = frames[-1] if isinstance(frames[-1], Mapping) else {}
    return (
        _actors_from_frame(first),
        _props_from_frame(first),
        _actors_from_frame(last),
        _props_from_frame(last),
    )


def _actors_from_frame(frame: Mapping[str, Any]) -> dict[str, Any]:
    actors: dict[str, Any] = {}
    raw = frame.get("actors")
    if not isinstance(raw, Mapping):
        return actors
    for actor_id, snap in raw.items():
        if not isinstance(snap, Mapping):
            continue
        position = _position_of(snap)
        actors[str(actor_id)] = {
            "position": position or [0.0, 0.0, 0.0],
            "pelvis": list(snap["pelvis"]) if isinstance(snap.get("pelvis"), (list, tuple)) else position,
        }
    return actors


def _props_from_frame(frame: Mapping[str, Any]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    raw = frame.get("props")
    if not isinstance(raw, Mapping):
        return props
    for prop_id, snap in raw.items():
        if not isinstance(snap, Mapping):
            continue
        position = snap.get("position") if isinstance(snap.get("position"), (list, tuple)) else [0.0, 0.0, 0.0]
        props[str(prop_id)] = {
            "owner": str(snap.get("owner") or ""),
            "device_state": str(snap.get("device_state") or ""),
            "position": [float(item) for item in list(position)[:3]],
            "state": str(snap.get("state") or ""),
        }
    return props


def invoke_godot_shot(
    task: ShotTask,
    workspace: ShotWorkspace,
    *,
    godot: Path | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Render one materialized shot with the shared Godot console binary."""
    stage_path = workspace.stage_path
    if stage_path.name != "stage3d.json" or not stage_path.is_file():
        raise RuntimeError(
            f"{task.task_id} needs a compiled stage3d.json before Godot can render it"
        )
    binary = resolve_godot(godot)
    movie = workspace.video_path.resolve()
    movie.parent.mkdir(parents=True, exist_ok=True)
    started_wall = time.time()
    command = build_godot_command(binary, task, movie)
    runner = run or subprocess.run
    completed = runner(
        command,
        cwd=ROOT,
        env=_stage_env(workspace.shot_dir, stage_path, task),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"Godot exited {completed.returncode} for {task.task_id}: {detail}")
    if not movie.is_file():
        raise RuntimeError(f"Godot did not write {movie}")
    result_path = workspace.shot_dir / "stage-result.json"
    result = _read_json_object(result_path)
    if result is None or not result.get("completed") or result.get("error"):
        raise RuntimeError(f"Godot did not finish {task.task_id}")
    if result_path.stat().st_mtime + 1.0 < started_wall:
        raise RuntimeError(f"stage-result.json for {task.task_id} was not written by this render")
    presented = result.get("presented_frames")
    if presented is not None and int(presented) != task.frame_count:
        raise RuntimeError(
            f"Godot presented {presented} frames for {task.task_id}, shot has {task.frame_count}"
        )
    start_actors: dict[str, Any] = {}
    start_props: dict[str, Any] = {}
    end_actors = result.get("end_actor_states") if isinstance(result.get("end_actor_states"), dict) else {}
    end_props = result.get("end_prop_states") if isinstance(result.get("end_prop_states"), dict) else {}
    telemetry = _read_json_object(workspace.shot_dir / "qc_telemetry.json")
    if telemetry is not None:
        start_actors, start_props, tele_end_actors, tele_end_props = end_states_from_telemetry(telemetry)
        if tele_end_actors:
            end_actors = tele_end_actors
        if tele_end_props:
            end_props = tele_end_props
    return {
        "video_path": str(movie),
        "end_actor_states": end_actors,
        "end_prop_states": end_props,
        "start_actor_states": start_actors,
        "start_prop_states": start_props,
    }


def concatenate_videos(
    paths: Sequence[Path],
    output: Path,
    *,
    ffmpeg_exe: str | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> Path:
    """Join shot videos in order using ffmpeg from ``imageio_ffmpeg``."""
    if not paths:
        raise ValueError("concatenate_videos needs at least one shot")
    if ffmpeg_exe is None:
        import imageio_ffmpeg

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    if not ffmpeg_exe:
        raise RuntimeError("imageio_ffmpeg did not provide an ffmpeg binary")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    list_path = output.parent / f"{output.stem}_concat.txt"
    lines = []
    for path in paths:
        escaped = Path(path).resolve().as_posix().replace("'", r"'\''")
        lines.append(f"file '{escaped}'\n")
    list_path.write_text("".join(lines), encoding="utf-8")
    command = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c",
        "copy",
        str(output),
    ]
    runner = run or subprocess.run
    completed = runner(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not output.is_file():
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"imageio_ffmpeg concat failed ({completed.returncode}): {detail}")
    return output


def _blank_record(task: ShotTask) -> dict[str, Any]:
    return {
        "status": "pending",
        "attempts": 0,
        "elapsed_sec": 0.0,
        "video_path": "",
        "sha256": "",
        "end_actor_states": {},
        "end_prop_states": {},
        "start_frame": task.start_frame,
        "end_frame": task.end_frame,
        "seed": task.seed,
        "tier": task.tier,
        "fps": task.fps,
        "width": task.width,
        "height": task.height,
        "shot_id": task.shot_id,
    }


def _fresh_state(document: Mapping[str, Any], tasks: Sequence[ShotTask]) -> dict[str, Any]:
    tier = tasks[0].tier
    return {
        "version": 1,
        "episode_id": episode_id_of(document),
        "tier": tier,
        "fps": tasks[0].fps,
        "width": tasks[0].width,
        "height": tasks[0].height,
        "seed": _episode_seed(document),
        "shots": {task.task_id: _blank_record(task) for task in tasks},
    }


def _state_header_matches(state: Mapping[str, Any], document: Mapping[str, Any], tasks: Sequence[ShotTask]) -> bool:
    if int(state.get("version") or 0) != 1:
        return False
    if str(state.get("episode_id") or "") != episode_id_of(document):
        return False
    if str(state.get("tier") or "") != tasks[0].tier:
        return False
    try:
        if int(state.get("fps")) != tasks[0].fps:
            return False
        if int(state.get("seed")) != _episode_seed(document):
            return False
        if int(state.get("width")) != tasks[0].width or int(state.get("height")) != tasks[0].height:
            return False
    except (TypeError, ValueError):
        return False
    return True


class RenderScheduler:
    """Render each shot, persist checkpoints, and concatenate one tier."""

    def __init__(
        self,
        out_dir: Path,
        *,
        runner: Callable[[ShotTask, ShotWorkspace], Mapping[str, Any]] | None = None,
        concat_runner: Callable[[Sequence[Path], Path], Any] | None = None,
        godot_bin: Path | None = None,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.runner = runner or self._default_runner
        self.concat_runner = concat_runner
        self.godot_bin = godot_bin
        self._lock = threading.Lock()

    def state_path(self) -> Path:
        return self.out_dir / STATE_NAME

    def _default_runner(self, task: ShotTask, workspace: ShotWorkspace) -> Mapping[str, Any]:
        return invoke_godot_shot(task, workspace, godot=self.godot_bin)

    def _read_state_unlocked(self) -> dict[str, Any]:
        path = self.state_path()
        if not path.is_file():
            raise FileNotFoundError(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("shots"), dict):
            raise ValueError(f"invalid checkpoint: {path}")
        return data

    def _write_state_unlocked(self, state: Mapping[str, Any], tasks: Sequence[ShotTask] | None = None) -> None:
        payload = dict(state)
        if tasks is not None:
            shots = payload.get("shots") or {}
            payload["shots"] = {
                task.task_id: shots[task.task_id]
                for task in tasks
                if task.task_id in shots
            }
        _atomic_write_json(self.state_path(), payload)

    def _prepare_workspace(self, document: Mapping[str, Any], task: ShotTask) -> ShotWorkspace:
        shot_dir = self.out_dir / "shots" / task.task_id
        stage_path = materialize_shot_input(document, task, shot_dir)
        return ShotWorkspace(
            out_dir=self.out_dir,
            shot_dir=shot_dir,
            stage_path=stage_path,
            video_path=shot_dir / "silent.avi",
        )

    def _continuity(self, tasks: Sequence[ShotTask], state: Mapping[str, Any]) -> dict[str, Any]:
        rows = []
        shots = state.get("shots") or {}
        for task in tasks:
            record = shots.get(task.task_id) or {}
            row: dict[str, Any] = {
                "shot_id": task.task_id,
                "end_actor_states": record.get("end_actor_states") or {},
                "end_prop_states": record.get("end_prop_states") or {},
            }
            if "start_actor_states" in record:
                row["start_actor_states"] = record.get("start_actor_states") or {}
            if "start_prop_states" in record:
                row["start_prop_states"] = record.get("start_prop_states") or {}
            rows.append(row)
        return verify_inter_shot_continuity(rows)

    def _render_one(self, document: Mapping[str, Any], task: ShotTask) -> tuple[str, BaseException | None]:
        with self._lock:
            state = self._read_state_unlocked()
            record = state["shots"][task.task_id]
            attempts = int(record.get("attempts") or 0) + 1
            record["attempts"] = attempts
            record["status"] = "running"
            record["start_frame"] = task.start_frame
            record["end_frame"] = task.end_frame
            record["seed"] = task.seed
            record["tier"] = task.tier
            record["fps"] = task.fps
            self._write_state_unlocked(state)
        started = time.perf_counter()
        try:
            workspace = self._prepare_workspace(document, task)
            result = self.runner(task, workspace)
            if not isinstance(result, Mapping):
                raise RuntimeError(f"{task.task_id} runner did not return a result object")
            video = Path(str(result.get("video_path") or workspace.video_path))
            if not video.is_file():
                raise RuntimeError(f"{task.task_id} did not write a video at {video}")
            elapsed = round(time.perf_counter() - started, 6)
            completed: dict[str, Any] = {
                "status": "completed",
                "attempts": attempts,
                "elapsed_sec": elapsed,
                "video_path": str(video.resolve()),
                "sha256": sha256_file(video),
                "end_actor_states": _jsonable(result.get("end_actor_states") or {}),
                "end_prop_states": _jsonable(result.get("end_prop_states") or {}),
                "start_frame": task.start_frame,
                "end_frame": task.end_frame,
                "seed": task.seed,
                "tier": task.tier,
                "fps": task.fps,
                "width": task.width,
                "height": task.height,
                "shot_id": task.shot_id,
            }
            if "start_actor_states" in result:
                completed["start_actor_states"] = _jsonable(result.get("start_actor_states") or {})
            if "start_prop_states" in result:
                completed["start_prop_states"] = _jsonable(result.get("start_prop_states") or {})
            with self._lock:
                state = self._read_state_unlocked()
                state["shots"][task.task_id] = completed
                self._write_state_unlocked(state)
            return task.task_id, None
        except Exception as exc:
            elapsed = round(time.perf_counter() - started, 6)
            with self._lock:
                state = self._read_state_unlocked()
                record = state["shots"][task.task_id]
                record["status"] = "failed"
                record["elapsed_sec"] = elapsed
                record["error"] = str(exc)
                self._write_state_unlocked(state)
            return task.task_id, exc

    def render(
        self,
        document: Mapping[str, Any],
        *,
        workers: int = 1,
        resume: bool = True,
        tier: str | None = None,
        video_name: str = "episode.mp4",
        executor_factory: Callable[..., Any] = ThreadPoolExecutor,
    ) -> dict[str, Any]:
        if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
            raise ValueError("--workers must be an integer >= 1")
        tasks = split_document(document, tier=tier)
        only_tier = assert_single_tier(tasks)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        state = _fresh_state(document, tasks)
        path = self.state_path()
        if resume and path.is_file():
            loaded = self._read_state_unlocked()
            if _state_header_matches(loaded, document, tasks):
                state = loaded
        skipped: list[str] = []
        pending: list[ShotTask] = []
        shots = state.setdefault("shots", {})
        for task in tasks:
            existing = shots.get(task.task_id)
            if resume and shot_checkpoint_valid(existing, task):
                skipped.append(task.task_id)
                continue
            if not isinstance(existing, dict):
                shots[task.task_id] = _blank_record(task)
            else:
                blank = _blank_record(task)
                blank["attempts"] = int(existing.get("attempts") or 0)
                shots[task.task_id] = blank
            pending.append(task)
        self._write_state_unlocked(state, tasks)

        rendered: list[str] = []
        failed: list[str] = []
        if pending:
            with executor_factory(max_workers=workers) as pool:
                futures = [pool.submit(self._render_one, document, task) for task in pending]
                for future in futures:
                    task_id, error = future.result()
                    if error is None:
                        rendered.append(task_id)
                    else:
                        failed.append(task_id)
        rendered.sort(key=lambda task_id: task_id)
        failed.sort()
        final_state = self._read_state_unlocked()
        if failed:
            raise RenderFailedError(failed, self.state_path())

        videos = [Path(str(final_state["shots"][task.task_id]["video_path"])) for task in tasks]
        output = self.out_dir / video_name
        if self.concat_runner is not None:
            self.concat_runner(videos, output)
        else:
            concatenate_videos(videos, output)
        continuity = self._continuity(tasks, final_state)
        return {
            "episode_id": episode_id_of(document),
            "tier": only_tier,
            "fps": tasks[0].fps,
            "width": tasks[0].width,
            "height": tasks[0].height,
            "seed": _episode_seed(document),
            "tasks": [task.to_dict() for task in tasks],
            "rendered": rendered,
            "skipped": skipped,
            "failed": failed,
            "workers": workers,
            "state_path": str(self.state_path()),
            "video_path": str(output),
            "continuity": continuity,
        }


def assemble_episode(
    tasks: Sequence[ShotTask],
    video_paths: Sequence[Path],
    output: Path,
    *,
    concat_runner: Callable[[Sequence[Path], Path], Any] | None = None,
) -> Path:
    """Concatenate shot videos after refusing mixed tiers."""
    assert_single_tier(tasks)
    if len(video_paths) != len(tasks):
        raise ValueError("assemble_episode needs one video per shot")
    ordered = [Path(path) for _, path in sorted(zip(tasks, video_paths), key=lambda pair: pair[0].index)]
    if concat_runner is not None:
        concat_runner(ordered, Path(output))
        return Path(output)
    return concatenate_videos(ordered, Path(output))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Split a stage into per-shot Godot renders and concatenate one tier.")
    parser.add_argument("--stage", required=True, type=Path, help="stage3d.json or render_plan.json")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--tier", default=None, help="force PREVIEW, STANDARD, or HIGH for every shot")
    parser.add_argument("--video-name", default="episode.mp4")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="write render_tasks.json and do not launch Godot")
    args = parser.parse_args(argv)

    document = load_document(args.stage)
    tasks = split_document(document, tier=args.tier)
    try:
        assert_single_tier(tasks)
    except TierMismatchError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out_dir = args.out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.dry_run:
        _atomic_write_json(out_dir / "render_tasks.json", {"shots": [task.to_dict() for task in tasks]})
        print(f"Wrote {len(tasks)} shot tasks to {out_dir / 'render_tasks.json'}")
        return 0
    scheduler = RenderScheduler(out_dir)
    try:
        result = scheduler.render(
            document,
            workers=args.workers,
            resume=not args.no_resume,
            tier=args.tier,
            video_name=args.video_name,
        )
    except (TierMismatchError, RenderFailedError, FileNotFoundError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"Tier {result['tier']}: rendered {len(result['rendered'])}, "
        f"skipped {len(result['skipped'])}, video {result['video_path']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
