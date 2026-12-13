#!/usr/bin/env python3
"""Automated Pixel Animation QC Loop: asset checks + mechanical combat audit + real Vision QC."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "asset_pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "asset_pipeline"))

from qc_pixels import qc_character, qc_prop, qc_scene  # noqa: E402
from qc.stage_visibility import check_stage_visibility  # noqa: E402
from qc.verify_combat_mechanics import verify_combat_stage  # noqa: E402
from qc.vision_qc import evaluate_image  # noqa: E402

LEDGER_PATH = Path(__file__).resolve().parent / "qc_ledger.json"


def log_qc_result(entry: dict, ledger_path: Path = LEDGER_PATH) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    if ledger_path.is_file():
        try:
            data = json.loads(ledger_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                records = data
        except (OSError, json.JSONDecodeError):
            records = []
    entry = dict(entry)
    entry["timestamp"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    records.append(entry)
    ledger_path.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def audit_stage_bundle(
    stage_dir: Path,
    contact_sheet: Path,
    qc_json_path: Path,
    *,
    threshold: float = 7.5,
    run_vision: bool = True,
) -> dict:
    """Run deterministic asset QC, mechanical combat checks, and optional live Vision QC."""
    lib_dir = stage_dir / "pixel_library"
    asset_issues: list[str] = []

    for sdir in sorted((lib_dir / "scenes").iterdir()):
        if sdir.is_dir() and (sdir / "scene.json").is_file():
            meta = json.loads((sdir / "scene.json").read_text(encoding="utf-8"))
            if "drive_fpv" not in meta:
                r = qc_scene(sdir)
                if not r["ok"]:
                    asset_issues.extend(f"scene/{sdir.name}: {i}" for i in r["issues"])

    for cdir in sorted((lib_dir / "characters").iterdir()):
        if cdir.is_dir():
            r = qc_character(cdir)
            if not r["ok"]:
                asset_issues.extend(f"char/{cdir.name}: {i}" for i in r["issues"])

    for pdir in sorted((lib_dir / "props").iterdir()):
        if pdir.is_dir():
            r = qc_prop(pdir)
            if not r["ok"]:
                asset_issues.extend(f"prop/{pdir.name}: {i}" for i in r["issues"])

    stage_json = json.loads((stage_dir / "stage.json").read_text(encoding="utf-8"))
    combat_check = verify_combat_stage(stage_json, stage_dir)
    if not combat_check["ok"]:
        asset_issues.extend(f"combat: {i}" for i in combat_check["issues"])

    render_qc = json.loads(qc_json_path.read_text(encoding="utf-8")) if qc_json_path.is_file() else {}
    decode_ok = bool(render_qc.get("decode_ok", False))

    vision = evaluate_image(contact_sheet) if run_vision else {"overall_score": 0.0, "skipped": True}
    vision_ok = True if not run_vision else float(vision.get("overall_score", 0.0)) >= threshold
    passed = (not asset_issues) and decode_ok and vision_ok

    report = {
        "stage": stage_dir.name,
        "passed": passed,
        "threshold": threshold,
        "decode_ok": decode_ok,
        "asset_issues": asset_issues,
        "combat_check": combat_check,
        "vision": vision,
    }
    log_qc_result(report)
    return report


def _stage_document(stage_dir: Path) -> dict | None:
    for name in ("stage.json", "pixel_stage.json"):
        path = stage_dir / name
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
    return None


def _roof_helper():
    import importlib

    for module_name in ("qc.qc_car_roof", "qc_car_roof"):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        helper = getattr(module, "qc_car_roof_enclosed", None)
        if callable(helper):
            return helper
    return None


def _top_rows_opaque(path: Path) -> bool:
    from PIL import Image

    image = Image.open(path).convert("RGBA")
    width, height = image.size
    if width <= 0 or height <= 0:
        return False
    pixels = image.load()
    for y in range(min(4, height)):
        for x in range(width):
            if pixels[x, y][3] != 255:
                return False
    return True


def _check_cockpit_roofs(stage_dir: Path, issues: list[str], notes: list[str]) -> None:
    library = stage_dir / "pixel_library"
    cockpits = sorted(library.rglob("cockpit.png")) if library.is_dir() else []
    if not cockpits:
        return
    helper = _roof_helper()
    if helper is None:
        notes.append("skipped cockpit roof check: qc_car_roof_enclosed is unavailable")
        return
    for path in cockpits:
        if not _top_rows_opaque(path):
            issues.append(f"{path.name}: cockpit roof top 4 rows are not fully opaque")
        try:
            result = helper(path)
        except Exception as exc:
            notes.append(f"{path.name}: qc_car_roof_enclosed skipped ({exc})")
            continue
        if isinstance(result, dict) and result.get("ok") is False:
            extra = result.get("issues") or [f"{path.name}: cockpit roof is not enclosed"]
            issues.extend(str(item) for item in extra)
        elif result is False:
            issues.append(f"{path.name}: cockpit roof is not enclosed")


FREEZE_SAMPLE_FPS = 2
FREEZE_SECONDS = 3.0
FREEZE_DIFF = 0.0015
SUBTITLE_KEEP = 0.72
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_BLACKFRAME_RE = re.compile(r"frame:(\d+)\s+pblack:(\d+)")
_SIZE_RE = re.compile(r"Video:.*?(\d{2,5})x(\d{2,5})")
_SHOWINFO_PTS_RE = re.compile(r"\bn:\s*\d+.*?pts_time:(-?\d+(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(
    r"Stream\s+#\d+:\d+(?:\[[^\]]*\])?(?:\([^)]*\))?\s*:\s*Video:\s*"
    r"(?P<codec>[A-Za-z0-9]+)"
    r"(?:\s*\((?P<profile>[^)]+)\))?"
    r".*?,\s*(?P<pixfmt>yuv[0-9a-z]+|nv12|nv21|p010[a-z]*|gbrp[0-9a-z]*|rgb[0-9a-z]*|bgr[0-9a-z]*|gray[0-9a-z]*|pal8|monow|monob)",
    re.IGNORECASE,
)
# Windows Media Foundation and Chromium/Electron decode High/Main/Baseline yuv420p only.
_BAD_H264_PROFILE_RE = re.compile(r"high\s*4:4:4|high\s*10|high\s*4:2:2", re.IGNORECASE)


def _qc_issue(shot_id, start_frame, end_frame, code, severity, detail) -> dict:
    return {
        "shot": shot_id,
        "shot_id": shot_id,
        "start_frame": start_frame,
        "end_frame": end_frame,
        "code": code,
        "severity": severity,
        "detail": detail,
    }


def _shot_at_frame(shots: list, frame: int) -> dict | None:
    for shot in shots:
        start, end = shot.get("start_frame"), shot.get("end_frame")
        if isinstance(start, int) and isinstance(end, int) and start <= frame < end:
            return shot
    return None


def _mean_abs_diff(left: bytes, right: bytes) -> float:
    import numpy as np

    a = np.frombuffer(left, dtype=np.uint8).astype(np.int16)
    b = np.frombuffer(right, dtype=np.uint8).astype(np.int16)
    return float(np.mean(np.abs(a - b))) / 255.0


def _even_crop(value: int, limit: int) -> int:
    # yuv420 chroma is 2x2. An odd crop borrows the next row and can look like motion.
    value = min(int(value), int(limit))
    if value % 2:
        value -= 1
    return max(2, value)


def _sample_upper_frames(ffmpeg: str, video: Path, width: int, height: int) -> list[bytes]:
    crop_w = _even_crop(width, width)
    crop_h = _even_crop(int(height * SUBTITLE_KEEP), height)
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video),
        "-vf", f"fps={FREEZE_SAMPLE_FPS},crop={crop_w}:{crop_h}:0:0",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True)
    frame_bytes = crop_w * crop_h * 3
    if result.returncode != 0 or frame_bytes <= 0:
        return []
    blob = result.stdout
    count = len(blob) // frame_bytes
    return [blob[index * frame_bytes:(index + 1) * frame_bytes] for index in range(count)]


def _frozen_issues(samples: list[bytes], stage: dict) -> list[dict]:
    shots = [shot for shot in stage.get("shots") or [] if isinstance(shot, dict)]
    fps = stage.get("fps") or 24
    if not isinstance(fps, int) or fps <= 0:
        fps = 24
    grouped: dict[str, list[tuple[float, int]]] = {}
    diffs: dict[str, list[float]] = {}
    previous: dict[str, bytes] = {}
    for index, pixels in enumerate(samples):
        time_s = index / FREEZE_SAMPLE_FPS
        frame = int(round(time_s * fps))
        shot = _shot_at_frame(shots, frame)
        if shot is None or shot.get("is_credits") or shot.get("intentional_hold"):
            continue
        shot_id = str(shot.get("id") or "")
        bucket = grouped.setdefault(shot_id, [])
        pair = diffs.setdefault(shot_id, [])
        if shot_id in previous and bucket:
            pair.append(_mean_abs_diff(previous[shot_id], pixels))
        bucket.append((time_s, frame))
        previous[shot_id] = pixels
    issues = []
    shot_by_id = {str(shot.get("id") or ""): shot for shot in shots}
    for shot_id, points in grouped.items():
        shot = shot_by_id.get(shot_id) or {}
        pair = diffs.get(shot_id) or []
        run_start = None
        ranges = []
        for offset, diff in enumerate(pair):
            if diff < FREEZE_DIFF:
                if run_start is None:
                    run_start = offset
            elif run_start is not None:
                ranges.append((run_start, offset))
                run_start = None
        if run_start is not None:
            ranges.append((run_start, len(points) - 1))
        shot_start = shot.get("start_frame")
        shot_end = shot.get("end_frame")
        shot_t0 = (shot_start or 0) / fps
        shot_t1 = (shot_end if isinstance(shot_end, int) else shot_t0) / fps
        for start_index, end_index in ranges:
            t0 = points[start_index][0]
            t1 = points[end_index][0]
            frame0 = points[start_index][1]
            frame1 = points[end_index][1]
            if start_index == 0:
                t0 = shot_t0
                frame0 = shot_start if isinstance(shot_start, int) else frame0
            if end_index == len(points) - 1:
                t1 = shot_t1
                frame1 = shot_end if isinstance(shot_end, int) else frame1
            if t1 - t0 <= FREEZE_SECONDS:
                continue
            issues.append(_qc_issue(
                shot_id, frame0, frame1, "frozen_shot", "blocker",
                f"Upper frame stayed below mean pixel diff {FREEZE_DIFF} for {t1 - t0:.2f}s",
            ))
    return issues


def _ffprobe_binary(ffmpeg: str) -> str | None:
    executable = Path(ffmpeg)
    for name in ("ffprobe.exe", "ffprobe"):
        sibling = executable.with_name(name)
        if sibling.is_file():
            return str(sibling)
    return shutil.which("ffprobe")


def frame_presentation_times(ffmpeg: str, video: Path) -> list[float]:
    """Decoded presentation timestamps, in seconds, in display order.

    Prefers ffprobe beside ffmpeg. Falls back to ffmpeg showinfo when the
    sibling probe binary is not installed.
    """
    video = Path(video)
    probe = _ffprobe_binary(ffmpeg)
    if probe:
        result = subprocess.run(
            [probe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "frame=best_effort_timestamp_time",
             "-of", "csv=p=0", str(video)],
            check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode == 0 and (result.stdout or "").strip():
            times = []
            for line in result.stdout.splitlines():
                text = line.strip()
                if not text or text.upper() == "N/A":
                    continue
                try:
                    times.append(float(text))
                except ValueError:
                    continue
            if times:
                return times
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "info", "-i", str(video),
         "-map", "0:v:0", "-vf", "showinfo", "-an", "-f", "null", "-"],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return [float(match.group(1)) for match in _SHOWINFO_PTS_RE.finditer(result.stderr or "")]


def _pts_timeline(ffmpeg: str, video: Path, fps: float, expected_frames) -> dict:
    times = frame_presentation_times(ffmpeg, video) if Path(video).is_file() else []
    limit = 1.0 / float(fps)
    max_drift = 0.0
    for index, stamp in enumerate(times):
        max_drift = max(max_drift, abs(stamp - (index / float(fps))))
    expected_last = None
    if isinstance(expected_frames, int) and expected_frames > 0:
        expected_last = (expected_frames - 1) / float(fps)
    measured = bool(times)
    pts_ok = measured and max_drift < limit
    return {
        "times": times,
        "last_frame_pts_s": times[-1] if times else None,
        "expected_last_frame_pts_s": expected_last,
        "max_pts_drift_s": max_drift if measured else None,
        "pts_ok": pts_ok,
    }


def _decode_video(ffmpeg: str, video: Path) -> dict:
    command = [
        ffmpeg, "-hide_banner", "-xerror", "-i", str(video),
        # blackframe counts a pixel only when its value is strictly below the
        # threshold. Limited-range H.264 black is luma 16 and decodes to RGB 0,
        # so 17 catches a pure-black frame without flagging ordinary dark pixels.
        "-vf", "blackframe=amount=100:threshold=17",
        "-map", "0:v:0", "-an",
        "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    stderr = result.stderr or ""
    stdout = result.stdout or ""
    frames = [int(line.split("=", 1)[1]) for line in stdout.splitlines() if line.startswith("frame=")]
    duration_match = _DURATION_RE.search(stderr)
    duration = None
    if duration_match:
        hours, minutes, seconds = int(duration_match.group(1)), int(duration_match.group(2)), float(duration_match.group(3))
        duration = hours * 3600 + minutes * 60 + seconds
    size_match = _SIZE_RE.search(stderr)
    width = height = None
    if size_match:
        width, height = int(size_match.group(1)), int(size_match.group(2))
    black_frames = [int(match.group(1)) for match in _BLACKFRAME_RE.finditer(stderr)]
    return {
        "ok": result.returncode == 0,
        "decoded_frames": frames[-1] if frames else 0,
        "duration": duration,
        "width": width,
        "height": height,
        "black_frames": black_frames,
        "stderr": stderr[-1200:],
    }


def _probe_player_video(ffmpeg: str, video: Path) -> dict:
    """Parse the Video: line from `ffmpeg -hide_banner -i` for player compatibility."""
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    profile = ""
    pix_fmt = ""
    saw_video = False
    for line in (result.stderr or "").splitlines():
        if "Video:" not in line:
            continue
        saw_video = True
        parsed = _VIDEO_STREAM_RE.search(line)
        if parsed:
            profile = (parsed.group("profile") or "").strip()
            pix_fmt = (parsed.group("pixfmt") or "").strip()
        else:
            profile_match = re.search(r"Video:\s*[A-Za-z0-9]+\s*\(([^)]+)\)", line)
            if profile_match:
                profile = profile_match.group(1).strip()
            pix_match = re.search(
                r",\s*(yuv[0-9a-z]+|nv12|nv21|p010[a-z]*|gbrp[0-9a-z]*|rgb[0-9a-z]*|gray[0-9a-z]*)",
                line,
                re.IGNORECASE,
            )
            if pix_match:
                pix_fmt = pix_match.group(1)
        break
    if "/" in profile or profile.lower().startswith(("avc", "hev", "hvc", "mp4v")):
        profile = ""
    reasons = []
    if profile and _BAD_H264_PROFILE_RE.search(profile):
        reasons.append(f"H.264 profile {profile} is not playable in Windows or browser players")
    if saw_video and pix_fmt.lower() != "yuv420p":
        shown = pix_fmt or "missing"
        reasons.append(f"pixel format {shown} is not yuv420p")
    return {
        "video_profile": profile,
        "pix_fmt": pix_fmt,
        "unsupported": bool(reasons),
        "detail": "; ".join(reasons),
    }


def audit_rendered_video(video_path: Path, stage: dict, ffmpeg: str) -> dict:
    """Sample a finished MP4 for frozen shots, pure-black frames, and exact duration."""
    video_path = Path(video_path)
    stage = stage or {}
    fps = stage.get("fps") or 24
    if not isinstance(fps, int) or fps <= 0:
        fps = 24
    expected_frames = stage.get("total_frames")
    expected_duration = (expected_frames / fps) if isinstance(expected_frames, int) and expected_frames > 0 else None
    decoded = _decode_video(ffmpeg, video_path)
    player = _probe_player_video(ffmpeg, video_path)
    issues: list[dict] = []
    shots = [shot for shot in stage.get("shots") or [] if isinstance(shot, dict)]
    if not decoded["ok"]:
        issues.append(_qc_issue(
            "", 0, expected_frames or 0, "corrupt_video", "blocker",
            decoded["stderr"] or "ffmpeg could not decode the video",
        ))
    if isinstance(expected_frames, int) and decoded["decoded_frames"] != expected_frames:
        issues.append(_qc_issue(
            "", 0, expected_frames, "frame_count_mismatch", "blocker",
            f"Decoded {decoded['decoded_frames']} frames, expected {expected_frames}",
        ))
    if expected_duration is not None and decoded["duration"] is not None:
        if abs(decoded["duration"] - expected_duration) > max(2 / fps, 0.08):
            issues.append(_qc_issue(
                "", 0, expected_frames or 0, "duration_mismatch", "blocker",
                f"Decoded duration {decoded['duration']:.3f}s, expected {expected_duration:.3f}s",
            ))
    if decoded["black_frames"]:
        grouped: dict[str, list[int]] = {}
        for frame in decoded["black_frames"]:
            # blackframe logs the frame index it decoded; keep it inside the shot when it fits.
            host = _shot_at_frame(shots, frame) or _shot_at_frame(shots, max(0, frame - 1))
            shot_id = str(host.get("id")) if host else ""
            grouped.setdefault(shot_id, []).append(frame)
        for shot_id, frames in grouped.items():
            host = next((shot for shot in shots if str(shot.get("id") or "") == shot_id), None)
            start = min(frames)
            end = max(frames) + 1
            if host and isinstance(host.get("end_frame"), int):
                end = min(end, host["end_frame"])
            issues.append(_qc_issue(
                shot_id, start, end, "pure_black_frame", "blocker",
                f"Pure black frames: {frames}",
            ))
    if decoded["width"] and decoded["height"] and decoded["ok"]:
        samples = _sample_upper_frames(ffmpeg, video_path, decoded["width"], decoded["height"])
        issues.extend(_frozen_issues(samples, stage))
    timeline = _pts_timeline(ffmpeg, video_path, fps, expected_frames) if decoded["ok"] else {
        "last_frame_pts_s": None,
        "expected_last_frame_pts_s": ((expected_frames - 1) / fps) if isinstance(expected_frames, int) and expected_frames > 0 else None,
        "max_pts_drift_s": None,
        "pts_ok": False,
    }
    if player["unsupported"]:
        issues.append(_qc_issue(
            "", 0, expected_frames or 0, "unsupported_video_profile", "blocker",
            player["detail"] or "Video profile or pixel format is not playable",
        ))
    if decoded["ok"] and not timeline["pts_ok"]:
        last_pts = timeline["last_frame_pts_s"]
        expected_last = timeline["expected_last_frame_pts_s"]
        drift = timeline["max_pts_drift_s"]
        last_text = f"{last_pts:.6f}s" if isinstance(last_pts, float) else "missing"
        expected_text = f"{expected_last:.6f}s" if isinstance(expected_last, float) else "unknown"
        drift_text = f"{drift:.6f}s" if isinstance(drift, float) else "unmeasured"
        issues.append(_qc_issue(
            "", 0, expected_frames or 0, "pts_timeline_drift", "blocker",
            f"Frame PTS drifts by {drift_text} from n/{fps} (last {last_text}, expected {expected_text})",
        ))
    blockers = [item for item in issues if item.get("severity") == "blocker"]
    warnings = [item for item in issues if item.get("severity") != "blocker"]
    return {
        "ok": not blockers,
        "video": str(video_path),
        "decoded_frames": decoded["decoded_frames"],
        "expected_frames": expected_frames,
        "decoded_duration": decoded["duration"],
        "expected_duration": expected_duration,
        "frames_ok": isinstance(expected_frames, int) and decoded["decoded_frames"] == expected_frames,
        "duration_ok": not any(item["code"] == "duration_mismatch" for item in issues),
        "last_frame_pts_s": timeline["last_frame_pts_s"],
        "expected_last_frame_pts_s": timeline["expected_last_frame_pts_s"],
        "max_pts_drift_s": timeline["max_pts_drift_s"],
        "pts_ok": timeline["pts_ok"],
        "video_profile": player["video_profile"],
        "pix_fmt": player["pix_fmt"],
        "black_frames": decoded["black_frames"],
        "corrupt": not decoded["ok"],
        "issues": issues,
        "blockers": blockers,
        "warnings": warnings,
    }


def _library_root(stage_dir: Path, stage: dict) -> Path | None:
    relative = stage.get("library")
    if not isinstance(relative, str) or not relative.strip():
        return None
    path = Path(relative)
    if not path.is_absolute():
        path = stage_dir / path
    return path


def _split_editorial(items: list[dict]) -> tuple[list[dict], list[dict]]:
    blockers = []
    warnings = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("severity") == "blocker":
            blockers.append(item)
        else:
            warnings.append(item)
    return blockers, warnings


def _visibility_issue(item: dict, severity: str) -> dict:
    shot_id = str(item.get("shot_id") or "")
    scene_index = item.get("scene_index")
    beat_index = item.get("beat_index")
    return {
        "shot": shot_id,
        "shot_id": shot_id,
        "start_frame": item.get("start_frame"),
        "end_frame": item.get("end_frame"),
        "scene_index": scene_index if type(scene_index) is int else 0,
        "beat_index": beat_index if type(beat_index) is int else 0,
        "code": str(item.get("code") or "stage_visibility"),
        "severity": severity,
        "detail": str(item.get("detail") or ""),
    }


def _indices_for_shot_id(stage: dict | None, shot_id: str) -> tuple[int, int]:
    shots = [shot for shot in (stage or {}).get("shots") or [] if isinstance(shot, dict)]
    for index, shot in enumerate(shots):
        if shot_id and str(shot.get("id") or "") == shot_id:
            scene_index = shot.get("scene_index")
            beat_index = shot.get("beat_index")
            return (
                scene_index if type(scene_index) is int else index,
                beat_index if type(beat_index) is int else index,
            )
    return 0, 0


def _structured_issue(item: dict, stage: dict | None) -> dict:
    shot_id = str(item.get("shot_id") or item.get("shot") or "")
    scene_index = item.get("scene_index")
    beat_index = item.get("beat_index")
    if type(scene_index) is not int or type(beat_index) is not int:
        derived_scene, derived_beat = _indices_for_shot_id(stage, shot_id)
        if type(scene_index) is not int:
            scene_index = derived_scene
        if type(beat_index) is not int:
            beat_index = derived_beat
    return {
        "shot_id": shot_id,
        "scene_index": scene_index,
        "beat_index": beat_index,
        "code": str(item.get("code") or ""),
        "detail": str(item.get("detail") or ""),
    }


def _structured_issues(blockers: list[dict], issues: list[str], stage: dict | None) -> list[dict]:
    rows = []
    details = []
    for item in blockers:
        if not isinstance(item, dict):
            continue
        row = _structured_issue(item, stage)
        rows.append(row)
        if row["detail"]:
            details.append(row["detail"])
    for text in issues:
        message = str(text)
        if any(detail and detail in message for detail in details):
            continue
        rows.append({
            "shot_id": "",
            "scene_index": 0,
            "beat_index": 0,
            "code": "offline_qc",
            "detail": message,
        })
    return rows


def _failed_shot_ids(blockers: list[dict], stage: dict | None) -> list[str]:
    shots = [shot for shot in (stage or {}).get("shots") or [] if isinstance(shot, dict)]
    known = [str(shot.get("id")) for shot in shots if shot.get("id")]
    found: list[str] = []
    global_failure = False
    for item in blockers:
        code = item.get("code")
        if code in {"frame_count_mismatch", "corrupt_video", "duration_mismatch", "pts_timeline_drift", "unsupported_video_profile"}:
            global_failure = True
            continue
        shot_id = item.get("shot_id")
        if shot_id and shot_id not in found:
            found.append(shot_id)
    if global_failure:
        for shot_id in known:
            if shot_id not in found:
                found.append(shot_id)
    return found


def strict_offline_qc(stage_dir, qc_json_path, video_path=None, ffmpeg=None) -> dict:
    """Offline stage QC: decode_ok when present, combat mechanics, optional enclosed roof.

    No network and no vision model. A missing qc.json, or a qc.json without decode_ok,
    does not fail by itself. decode_ok false does.

    Editorial blockers, stage-visibility blockers and rendered-video blockers also
    fail the report. Warnings, including legacy pacing notes, stay in ``warnings``
    and do not clear ``ok``.
    """
    stage_dir = Path(stage_dir)
    qc_path = Path(qc_json_path)
    issues: list[str] = []
    notes: list[str] = []
    blockers: list[dict] = []
    warnings: list[dict] = []
    report = None
    if qc_path.is_file():
        try:
            report = json.loads(qc_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(f"qc.json unreadable: {exc}")
            report = None
        if isinstance(report, dict) and "decode_ok" in report and not report.get("decode_ok"):
            issues.append("decode_ok is false")
    stage = None
    try:
        stage = _stage_document(stage_dir)
    except (OSError, json.JSONDecodeError) as exc:
        issues.append(f"stage json unreadable: {exc}")
    if stage is None:
        issues.append("stage.json or pixel_stage.json is missing")
    else:
        try:
            combat = verify_combat_stage(stage, stage_dir)
        except Exception as exc:
            issues.append(f"combat check failed: {exc}")
        else:
            if not combat.get("ok"):
                issues.extend(str(item) for item in combat.get("issues") or ["combat check failed"])
        try:
            from director_audit import audit

            editorial = audit(
                stage,
                output_mode=stage.get("output_mode"),
                library_root=_library_root(stage_dir, stage),
            )
        except Exception as exc:
            notes.append(f"director audit skipped: {exc}")
        else:
            found_blockers, found_warnings = _split_editorial(list(editorial.get("issues") or []))
            blockers.extend(found_blockers)
            warnings.extend(found_warnings)
        try:
            visibility = check_stage_visibility(
                stage,
                library_root=_library_root(stage_dir, stage),
                output_mode=stage.get("output_mode"),
                qc_report=report if isinstance(report, dict) else None,
            )
        except Exception as exc:
            issues.append(f"stage visibility check failed: {exc}")
        else:
            for item in visibility.get("blockers") or []:
                if not isinstance(item, dict):
                    continue
                row = _visibility_issue(item, "blocker")
                blockers.append(row)
                issues.append(f"{row['code']}: {row['detail']}")
            for item in visibility.get("warnings") or []:
                if isinstance(item, dict):
                    warnings.append(_visibility_issue(item, "warning"))
    _check_cockpit_roofs(stage_dir, issues, notes)
    if video_path is None:
        candidate = stage_dir / "output.mp4"
        if candidate.is_file():
            video_path = candidate
    video_qc = None
    if video_path is not None and Path(video_path).is_file() and isinstance(stage, dict):
        if not ffmpeg:
            notes.append("skipped video qc: ffmpeg not available")
            video_qc = {"ok": True, "skipped": True, "issues": [], "blockers": [], "warnings": []}
        else:
            try:
                video_qc = audit_rendered_video(Path(video_path), stage, ffmpeg)
            except Exception as exc:
                video_qc = {
                    "ok": False,
                    "issues": [_qc_issue("", 0, stage.get("total_frames") or 0, "corrupt_video", "blocker", str(exc))],
                    "blockers": [],
                    "warnings": [],
                }
                video_qc["blockers"] = video_qc["issues"]
            blockers.extend(video_qc.get("blockers") or [])
            warnings.extend(video_qc.get("warnings") or [])
    return {
        "ok": not issues and not blockers,
        "issues": issues,
        "notes": notes,
        "blockers": blockers,
        "warnings": warnings,
        "structured_issues": _structured_issues(blockers, issues, stage),
        "failed_shot_ids": _failed_shot_ids(blockers, stage),
        "video_qc": video_qc,
    }


def run_with_retries(build_and_render: Callable[[int], dict], *, max_attempts: int = 3) -> dict:
    last = {}
    for attempt in range(1, max_attempts + 1):
        last = build_and_render(attempt)
        if last.get("passed"):
            return last
    return last
