#!/usr/bin/env python3
"""Benchmark baseline vs cinematic rendering on one CPU, one Godot binary, one resolution.

Dry-run mode writes synthetic telemetry so metric math can be tested without launching
Godot. A real run times the same binary at the same ``--resolution``. Mesa Lavapipe and
Godot's Vulkan Mobile renderer are probed and reported as available or skipped; they are
not assumed. API spend is read from the asset ledger and ``configs/budget.json``.

    python tools/m7/benchmark_render.py --dry-run
    python tools/m7/benchmark_render.py --baseline-stage stage.json --cinematic-stage stage.json
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.m7.render_scheduler import (  # noqa: E402
    find_godot,
    godot_argv,
)

DEFAULT_OUT = ROOT / "outputs" / "quality_reports"
DEFAULT_LEDGER = ROOT / "media" / "assets3d" / "ledger.json"
DEFAULT_BUDGET = ROOT / "configs" / "budget.json"
DEFAULT_BASELINE_STAGE = ROOT / "media" / "m6_3d" / "episode_demo" / "act4_bay" / "stage3d.json"
DEFAULT_CINEMATIC_STAGE = ROOT / "outputs" / "golden_frames" / "gf_12_layered_climax" / "stage3d.json"
REPORT_JSON = "benchmark_report.json"
REPORT_MD = "BENCHMARK_REPORT.md"
REQUIRED_GODOT_VERSION = "4.7.2"
DEFAULT_MAX_FRAMES = 72
_ASSET_KEYS = {"model", "image", "meta", "glb", "module_glb"}
LAVAPIPE_RE = re.compile(r"lava\s*pipe|llvmpipe|vulkan_lvp|lvp_icd", re.IGNORECASE)

# Fixed synthetic samples. These are not measurements.
SYNTHETIC_SAMPLES = {
    "baseline": {
        "total_frames": 240,
        "elapsed_sec": 12.0,
        "peak_memory_mb": 512.0,
        "cache_hits": 8,
        "cache_misses": 2,
        "failures": 0,
        "attempts": 10,
        "output_fps": 24,
    },
    "cinematic": {
        "total_frames": 240,
        "elapsed_sec": 30.0,
        "peak_memory_mb": 768.0,
        "cache_hits": 5,
        "cache_misses": 5,
        "failures": 1,
        "attempts": 10,
        "output_fps": 24,
    },
}


def compute_profile_metrics(sample: Mapping[str, Any]) -> dict[str, Any]:
    """Turn one profile's counters into the benchmark metrics.

    Undefined rates (no elapsed time, no cache counters, no attempts) are ``None``
    rather than a fabricated zero.
    """
    if "total_frames" not in sample or "elapsed_sec" not in sample:
        raise ValueError("telemetry needs total_frames and elapsed_sec")
    total_frames = int(sample["total_frames"])
    elapsed = float(sample["elapsed_sec"])
    if total_frames < 0 or elapsed < 0:
        raise ValueError("total_frames and elapsed_sec must be >= 0")
    output_fps = int(sample.get("output_fps") or 0)
    fps = (total_frames / elapsed) if elapsed > 0 and total_frames > 0 else None
    ms_per_frame = (elapsed * 1000.0 / total_frames) if total_frames > 0 and elapsed >= 0 else None
    if total_frames == 0:
        ms_per_frame = None
    video_seconds = (total_frames / output_fps) if output_fps > 0 and total_frames > 0 else None
    render_minutes = (elapsed / video_seconds) if video_seconds else None
    if "cache_hits" in sample or "cache_misses" in sample:
        hits = int(sample.get("cache_hits") or 0)
        misses = int(sample.get("cache_misses") or 0)
        cache_hit_rate = (hits / (hits + misses)) if (hits + misses) else None
    else:
        hits = None
        misses = None
        cache_hit_rate = None
    if "attempts" in sample or "failures" in sample:
        attempts = int(sample.get("attempts") or 0)
        failures = int(sample.get("failures") or 0)
        failure_rate = (failures / attempts) if attempts else None
    else:
        attempts = None
        failures = None
        failure_rate = None
    peak = sample.get("peak_memory_mb")
    metrics = {
        "total_frames": total_frames,
        "elapsed_sec": elapsed,
        "fps": fps,
        "ms_per_frame": ms_per_frame,
        "peak_memory_mb": None if peak is None else float(peak),
        "output_fps": output_fps or None,
        "video_seconds": video_seconds,
        "render_minutes_per_video_minute": render_minutes,
        "cache_hits": hits,
        "cache_misses": misses,
        "cache_hit_rate": cache_hit_rate,
        "failures": failures,
        "attempts": attempts,
        "failure_rate": failure_rate,
    }
    for key in (
        "source_total_frames",
        "wall_elapsed_sec",
        "godot_returncode",
        "renderer_log",
        "requested_frames",
        "slice_start",
        "shot_ids",
        "extended",
        "result_missing",
        "movie_bytes",
        "godot_cpu_sec",
        "godot_cpu_ms_per_frame",
        "godot_gpu_sec",
        "godot_gpu_ms_per_frame",
    ):
        if key in sample:
            metrics[key] = sample[key]
    return metrics


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _micro_usd(entry: Mapping[str, Any], key: str) -> int:
    value = entry.get(key)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"ledger {key} must be a number")
    return int(value)


def _entry_month(entry: Mapping[str, Any]) -> str | None:
    raw = str(entry.get("created_at") or entry.get("updated_at") or "")
    return raw[:7] if len(raw) >= 7 and raw[4] == "-" else None


def _is_cache_hit(entry: Mapping[str, Any]) -> bool:
    if bool(entry.get("cached")):
        return True
    return str(entry.get("status") or "").upper() in {"CACHE_HIT", "CACHED"}


def read_api_spend(
    ledger_path: Path | None = None,
    budget_path: Path | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Sum ledger spend the same way ``tools/fal_assets.py`` commits it, and apply budget caps.

    COMPLETED entries add ``final_micro_usd``. SUBMITTED entries add their reservation.
    FAILED entries are not billed. Cache hits are counted and not billed again.
    """
    ledger_file = Path(ledger_path) if ledger_path is not None else DEFAULT_LEDGER
    budget_file = Path(budget_path) if budget_path is not None else DEFAULT_BUDGET
    if not budget_file.is_file():
        raise FileNotFoundError(f"budget not found: {budget_file}")
    budget = _load_json(budget_file)
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    month_key = moment.astimezone(timezone.utc).strftime("%Y-%m")
    entries: list[dict[str, Any]] = []
    ledger_found = ledger_file.is_file()
    if ledger_found:
        ledger = _load_json(ledger_file)
        raw_entries = ledger.get("entries") or []
        if not isinstance(raw_entries, list):
            raise ValueError(f"{ledger_file} entries must be a list")
        entries = [entry for entry in raw_entries if isinstance(entry, dict)]

    completed_micro = 0
    reserved_micro = 0
    month_micro = 0
    cache_hits = 0
    billed = 0
    failed = 0
    largest_micro = 0
    task_cap = float(budget.get("max_usd_per_task") or 0)
    month_cap = float(budget.get("max_usd_per_month") or 0)
    over_task: list[str] = []
    for entry in entries:
        status = str(entry.get("status") or "")
        if _is_cache_hit(entry):
            cache_hits += 1
            continue
        if status == "COMPLETED":
            amount = _micro_usd(entry, "final_micro_usd")
            if amount == 0 and entry.get("reserved_micro_usd") is not None and entry.get("final_micro_usd") is None:
                amount = _micro_usd(entry, "reserved_micro_usd")
            completed_micro += amount
            billed += 1
            largest_micro = max(largest_micro, amount)
            if task_cap and amount / 1_000_000 > task_cap:
                over_task.append(str(entry.get("asset_id") or entry.get("request_id") or "entry"))
            if _entry_month(entry) == month_key:
                month_micro += amount
        elif status == "SUBMITTED":
            amount = _micro_usd(entry, "reserved_micro_usd")
            reserved_micro += amount
            largest_micro = max(largest_micro, amount)
            if _entry_month(entry) == month_key:
                month_micro += amount
        elif status == "FAILED":
            failed += 1

    completed_usd = completed_micro / 1_000_000
    reserved_usd = reserved_micro / 1_000_000
    month_usd = month_micro / 1_000_000
    cache_denom = cache_hits + billed
    within_month = month_usd <= month_cap if month_cap else True
    within_task = not over_task
    halt_flag = bool(budget.get("halt_on_budget_exceeded"))
    exceeded = (not within_month) or (not within_task)
    return {
        "ledger_path": str(ledger_file),
        "ledger_found": ledger_found,
        "budget_path": str(budget_file),
        "entry_count": len(entries),
        "completed_count": billed,
        "failed_count": failed,
        "cache_hit_count": cache_hits,
        "ledger_cache_hit_rate": (cache_hits / cache_denom) if cache_denom else None,
        "completed_spend_usd": completed_usd,
        "reserved_usd": reserved_usd,
        "committed_spend_usd": completed_usd + reserved_usd,
        "month": month_key,
        "month_spend_usd": month_usd,
        "largest_entry_usd": largest_micro / 1_000_000,
        "max_usd_per_task": task_cap,
        "max_usd_per_month": month_cap,
        "paid_api_enabled": bool(budget.get("paid_api_enabled")),
        "fal_enabled": bool(budget.get("fal_enabled")),
        "halt_on_budget_exceeded": halt_flag,
        "within_task_cap": within_task,
        "within_month_cap": within_month,
        "entries_over_task_cap": over_task,
        "halt_recommended": bool(halt_flag and exceeded),
    }


def probe_lavapipe(
    *,
    vulkaninfo_text: str | None = None,
    icd_paths: list[str] | None = None,
    search_environment: bool = True,
    vulkaninfo_runner: Callable[[], str | None] | None = None,
) -> dict[str, Any]:
    """Report Mesa Lavapipe and Vulkan Mobile without claiming a device we did not find.

    Vulkan Mobile is the Godot ``mobile`` renderer. This probe does not launch it.
    Availability stays false and the result is marked skipped until a real init succeeds.
    """
    evidence: list[str] = []
    found = False
    if vulkaninfo_text is not None:
        if LAVAPIPE_RE.search(vulkaninfo_text):
            found = True
            evidence.append("vulkaninfo text names Lavapipe or llvmpipe")
        elif vulkaninfo_text.strip():
            evidence.append("vulkaninfo text has no Lavapipe device")
        else:
            evidence.append("vulkaninfo text was empty")
    elif search_environment:
        if vulkaninfo_runner is not None:
            text = vulkaninfo_runner()
            if text and LAVAPIPE_RE.search(text):
                found = True
                evidence.append("vulkaninfo runner names Lavapipe or llvmpipe")
            elif text:
                evidence.append("vulkaninfo runner has no Lavapipe device")
            else:
                evidence.append("vulkaninfo runner returned nothing")
        else:
            binary = shutil.which("vulkaninfo") or shutil.which("vulkaninfo.exe")
            if not binary:
                evidence.append("vulkaninfo is not on PATH")
            else:
                try:
                    completed = subprocess.run(
                        [binary, "--summary"],
                        check=False,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=5,
                    )
                    text = ((completed.stdout or "") + "\n" + (completed.stderr or ""))[:200_000]
                    if LAVAPIPE_RE.search(text):
                        found = True
                        evidence.append("vulkaninfo --summary names Lavapipe or llvmpipe")
                    elif completed.returncode != 0:
                        evidence.append(f"vulkaninfo exited {completed.returncode} without Lavapipe")
                    else:
                        evidence.append("vulkaninfo --summary has no Lavapipe device")
                except (OSError, subprocess.TimeoutExpired) as exc:
                    evidence.append(f"vulkaninfo failed: {exc}")

    paths: list[str] = []
    if icd_paths is not None:
        paths.extend(icd_paths)
    elif search_environment:
        for key in ("VK_ICD_FILENAMES", "VK_DRIVER_FILES"):
            raw = os.environ.get(key, "")
            if raw:
                paths.extend(part for part in raw.split(os.pathsep) if part)
                evidence.append(f"{key} is set")
            else:
                evidence.append(f"{key} is unset")
    for icd in paths:
        candidate = Path(icd)
        label = candidate.name + " " + str(candidate)
        if LAVAPIPE_RE.search(label):
            if candidate.is_file() or icd_paths is not None:
                found = True
                evidence.append(f"ICD path names Lavapipe: {candidate.name}")
        elif candidate.is_file():
            try:
                body = candidate.read_text(encoding="utf-8", errors="replace")[:8000]
            except OSError:
                body = ""
            if LAVAPIPE_RE.search(body):
                found = True
                evidence.append(f"ICD file contents name Lavapipe: {candidate.name}")

    if found:
        lavapipe = {
            "name": "Mesa Lavapipe",
            "available": True,
            "skipped": False,
            "reason": "Mesa Lavapipe was identified from vulkaninfo or a Vulkan ICD path.",
            "evidence": evidence,
        }
        mobile_reason = (
            "Lavapipe is present, but the Godot Vulkan Mobile renderer was not started. "
            "Availability was not assumed."
        )
    else:
        lavapipe = {
            "name": "Mesa Lavapipe",
            "available": False,
            "skipped": True,
            "reason": "Mesa Lavapipe was not found. The software Vulkan path was skipped.",
            "evidence": evidence,
        }
        mobile_reason = (
            "Vulkan Mobile was not started. No Mesa Lavapipe ICD was available, "
            "and this probe does not treat a discrete GPU as Lavapipe."
        )
    return {
        "lavapipe": lavapipe,
        "vulkan_mobile": {
            "name": "Godot Vulkan Mobile",
            "available": False,
            "skipped": True,
            "reason": mobile_reason,
            "rendering_method": "mobile",
        },
    }


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def build_benchmark_report(
    *,
    baseline: Mapping[str, Any],
    cinematic: Mapping[str, Any],
    api_spend: Mapping[str, Any],
    probe: Mapping[str, Any],
    godot_bin: str | None,
    width: int,
    height: int,
    mode: str,
    godot_launched: bool,
    rendering_method: str = "gl_compatibility",
) -> dict[str, Any]:
    baseline_metrics = compute_profile_metrics(baseline)
    cinematic_metrics = compute_profile_metrics(cinematic)
    return {
        "version": 1,
        "mode": mode,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "godot_launched": bool(godot_launched),
        "godot_bin": godot_bin,
        "same_godot_binary": True,
        "same_resolution": True,
        "resolution": {"width": int(width), "height": int(height)},
        "rendering_method": rendering_method,
        "baseline": {"profile": "baseline", "measured": bool(godot_launched), **baseline_metrics},
        "cinematic": {"profile": "cinematic", "measured": bool(godot_launched), **cinematic_metrics},
        "comparison": {
            "same_godot_binary": True,
            "same_resolution": True,
            "elapsed_ratio_cinematic_over_baseline": _ratio(
                cinematic_metrics["elapsed_sec"], baseline_metrics["elapsed_sec"]
            ),
            "fps_ratio_cinematic_over_baseline": _ratio(
                cinematic_metrics["fps"], baseline_metrics["fps"]
            ),
            "render_minutes_ratio_cinematic_over_baseline": _ratio(
                cinematic_metrics["render_minutes_per_video_minute"],
                baseline_metrics["render_minutes_per_video_minute"],
            ),
        },
        "software_renderer": probe,
        "api_spend": dict(api_spend),
        "notes": (
            "Synthetic telemetry. Godot was not launched."
            if mode == "synthetic"
            else (
                "Measured with one Godot binary at one resolution. "
                "Elapsed seconds and FPS use the player frame clock in stage-result.json, "
                "after the set is built. Wall seconds include process startup and scene load. "
                "A profile cache hit rate is present only when that run reports cache counters. "
                "This benchmark does not call fal; new M7 API spend is $0."
            )
        ),
    }


def _format_number(value: object) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def format_benchmark_markdown(report: Mapping[str, Any]) -> str:
    resolution = report.get("resolution") or {}
    baseline = report.get("baseline") or {}
    cinematic = report.get("cinematic") or {}
    spend = report.get("api_spend") or {}
    software = report.get("software_renderer") or {}
    lavapipe = software.get("lavapipe") or {}
    mobile = software.get("vulkan_mobile") or {}
    rows = (
        ("Total frames", "total_frames"),
        ("Elapsed seconds", "elapsed_sec"),
        ("Wall seconds", "wall_elapsed_sec"),
        ("FPS", "fps"),
        ("Milliseconds per frame", "ms_per_frame"),
        ("Godot CPU ms per frame", "godot_cpu_ms_per_frame"),
        ("Godot GPU ms per frame", "godot_gpu_ms_per_frame"),
        ("Peak memory MB", "peak_memory_mb"),
        ("Render minutes per video minute", "render_minutes_per_video_minute"),
        ("Cache hit rate", "cache_hit_rate"),
        ("Failure rate", "failure_rate"),
    )
    version = report.get("godot_version")
    version_text = f" version `{version}`" if version else ""
    lines = [
        "# Render benchmark",
        "",
        str(report.get("notes") or ""),
        "",
        (
            f"Godot binary: `{report.get('godot_bin') or 'not found'}`{version_text} "
            "(same binary for baseline and cinematic)."
        ),
        (
            f"Resolution: {resolution.get('width')}x{resolution.get('height')} "
            "(same resolution for both profiles)."
        ),
        f"Rendering method: `{report.get('rendering_method')}`.",
        f"Godot launched: {'yes' if report.get('godot_launched') else 'no'}.",
        "",
        "| Metric | Baseline | Cinematic |",
        "| --- | ---: | ---: |",
    ]
    for label, key in rows:
        lines.append(
            f"| {label} | {_format_number(baseline.get(key))} | {_format_number(cinematic.get(key))} |"
        )
    sources = report.get("sources") if isinstance(report.get("sources"), Mapping) else {}
    if sources:
        lines.extend([
            "",
            "## Frame window",
            "",
            f"- Requested frames: {sources.get('max_frames')}.",
            f"- Baseline stage: `{sources.get('baseline_stage')}`.",
            (
                f"- Baseline slice start {sources.get('baseline_slice_start')}, "
                f"source frames {sources.get('baseline_source_frames')}, "
                f"extended: {'yes' if sources.get('baseline_extended') else 'no'}, "
                f"shots: {sources.get('baseline_shot_ids')}."
            ),
            f"- Cinematic stage: `{sources.get('cinematic_stage')}`.",
            (
                f"- Cinematic slice start {sources.get('cinematic_slice_start')}, "
                f"source frames {sources.get('cinematic_source_frames')}, "
                f"extended: {'yes' if sources.get('cinematic_extended') else 'no'}, "
                f"shots: {sources.get('cinematic_shot_ids')}."
            ),
            (
                f"- Movie bytes: baseline {sources.get('baseline_movie_bytes')}, "
                f"cinematic {sources.get('cinematic_movie_bytes')}."
            ),
            str(sources.get("note") or ""),
        ])
    lavapipe_word = "available" if lavapipe.get("available") else "skipped"
    mobile_word = "available" if mobile.get("available") else "skipped"
    lines.extend([
        "",
        "## Software Vulkan",
        "",
        f"- Mesa Lavapipe: {lavapipe_word}. {lavapipe.get('reason') or ''}",
        f"- Vulkan Mobile: {mobile_word}. {mobile.get('reason') or ''}",
        "- Launch flags: `--rendering-method gl_compatibility --rendering-driver opengl3`. Vulkan Mobile was not requested.",
        "",
        "## Player log",
        "",
    ])
    log_lines = []
    for label, block in (("Baseline", baseline), ("Cinematic", cinematic)):
        for line in block.get("renderer_log") or []:
            log_lines.append(f"- {label}: {line}")
    if log_lines:
        lines.extend(log_lines)
    else:
        lines.append("- The player log did not name Lavapipe, llvmpipe, or a Vulkan device.")
    lines.extend([
        "",
        "## API spend",
        "",
        f"- Ledger found: {'yes' if spend.get('ledger_found') else 'no'}.",
        "- New fal spend for this benchmark: $0. The benchmark does not call fal.",
        f"- Historical completed spend USD: {_format_number(spend.get('completed_spend_usd'))}.",
        f"- Reserved USD: {_format_number(spend.get('reserved_usd'))}.",
        f"- Committed spend USD: {_format_number(spend.get('committed_spend_usd'))}.",
        f"- Month {spend.get('month') or ''} spend USD: {_format_number(spend.get('month_spend_usd'))}.",
        f"- Month cap USD: {_format_number(spend.get('max_usd_per_month'))}.",
        f"- Task cap USD: {_format_number(spend.get('max_usd_per_task'))}.",
        f"- Within month cap: {'yes' if spend.get('within_month_cap') else 'no'}.",
        f"- Within task cap: {'yes' if spend.get('within_task_cap') else 'no'}.",
        f"- Paid API enabled: {'yes' if spend.get('paid_api_enabled') else 'no'}.",
        f"- Halt recommended: {'yes' if spend.get('halt_recommended') else 'no'}.",
        f"- Ledger cache hit rate: {_format_number(spend.get('ledger_cache_hit_rate'))}.",
        "",
    ])
    return "\n".join(lines)


def write_benchmark_outputs(report: Mapping[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / REPORT_JSON
    md_path = out_dir / REPORT_MD
    temporary = json_path.parent / f"{json_path.name}.tmp"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, json_path)
    md_path.write_text(format_benchmark_markdown(report), encoding="utf-8")
    return json_path, md_path


def _process_tree_pids(root_pid: int) -> list[int]:
    """PIDs in a Windows process tree. ``godot_console.exe`` is a stub around the real engine."""
    if os.name != "nt" or root_pid <= 0:
        return [root_pid] if root_pid > 0 else []

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32FirstW.restype = ctypes.c_int
    kernel.Process32NextW.restype = ctypes.c_int
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid = ctypes.c_void_p(-1).value
    if not snapshot or snapshot == invalid:
        return [root_pid]
    children: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    found: list[int] = []
    stack = [int(root_pid)]
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        found.append(pid)
        stack.extend(children.get(pid, []))
    return found or [root_pid]


def _process_memory_mb(pid: int) -> float:
    """Peak working set of a live process, in MB. Returns 0 when it cannot be read."""
    if pid <= 0:
        return 0.0
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        handle = kernel.OpenProcess(0x0400 | 0x0010, False, int(pid))
        if not handle:
            return 0.0
        try:
            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
            if not ok:
                return 0.0
            return float(counters.PeakWorkingSetSize) / (1024.0 * 1024.0)
        finally:
            kernel.CloseHandle(handle)
    status = Path(f"/proc/{pid}/status")
    try:
        text = status.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0.0
    match = re.search(r"^VmHWM:\s+(\d+)\s+kB", text, re.MULTILINE)
    if not match:
        match = re.search(r"^VmRSS:\s+(\d+)\s+kB", text, re.MULTILINE)
    if not match:
        return 0.0
    return float(match.group(1)) / 1024.0


def _tree_memory_mb(root_pid: int) -> float:
    """Highest peak working set in the process tree, in MB.

    The console entry point stays near 7 MB and launches the real Godot process.
    The number reported here is that engine process, not the stub.
    """
    peaks = [_process_memory_mb(pid) for pid in _process_tree_pids(root_pid)]
    return max(peaks) if peaks else 0.0


def _is_asset_key(key: str) -> bool:
    return key in _ASSET_KEYS or key.endswith("library") or key.endswith("_texture") or key.endswith("_model")


def _absolutize_assets(value: Any, base: Path) -> Any:
    """Rewrite stage-relative model paths to absolute paths so a copied stage still loads."""
    if isinstance(value, dict):
        rewritten: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if isinstance(item, str) and _is_asset_key(name):
                rewritten[name] = _absolute_asset(item, base)
            else:
                rewritten[name] = _absolutize_assets(item, base)
        return rewritten
    if isinstance(value, list):
        return [_absolutize_assets(item, base) for item in value]
    return value


def _absolute_asset(raw: str, base: Path) -> str:
    text = raw.strip()
    if not text or text.startswith("res://") or text.startswith("user://"):
        return text
    path = Path(text)
    if path.is_absolute():
        return path.as_posix()
    return (base / path).resolve().as_posix()


def _interval_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and isinstance(value[0], dict)
        and any(("from" in row or "to" in row) for row in value if isinstance(row, dict))
    )


def _rebase_intervals(rows: list[Any], origin: int, limit: int) -> list[Any]:
    end = origin + limit
    kept: list[Any] = []
    for row in rows:
        if not isinstance(row, dict) or ("from" not in row and "to" not in row):
            kept.append(row)
            continue
        start = int(row.get("from") or 0)
        has_to = "to" in row
        stop = int(row["to"]) if has_to else start + 1
        if stop <= origin or start >= end:
            continue
        cloned = dict(row)
        cloned["from"] = max(0, start - origin)
        if has_to:
            cloned["to"] = min(limit, max(cloned["from"] + 1, stop - origin))
        kept.append(cloned)
    return kept


def _rebase_tree(node: Any, origin: int, limit: int) -> Any:
    if isinstance(node, dict):
        rewritten: dict[str, Any] = {}
        for key, item in node.items():
            if key in {"cameras", "camera", "shots"}:
                rewritten[str(key)] = item
            elif _interval_list(item):
                rewritten[str(key)] = _rebase_intervals(item, origin, limit)
            else:
                rewritten[str(key)] = _rebase_tree(item, origin, limit)
        return rewritten
    if isinstance(node, list):
        if _interval_list(node):
            return _rebase_intervals(node, origin, limit)
        return [_rebase_tree(item, origin, limit) for item in node]
    return node


def _extend_intervals(node: Any, old_end: int, new_end: int) -> None:
    if isinstance(node, dict):
        for key, item in node.items():
            if key in {"cameras", "camera"}:
                continue
            _extend_intervals(item, old_end, new_end)
        return
    if not isinstance(node, list):
        return
    if _interval_list(node):
        for row in node:
            if isinstance(row, dict) and int(row.get("to") or 0) == old_end:
                row["to"] = new_end
        return
    for item in node:
        _extend_intervals(item, old_end, new_end)


def _rescale_shot_clock(shot: dict[str, Any], old_frames: int, new_frames: int) -> None:
    if old_frames <= 0 or old_frames == new_frames:
        return
    start = int(shot.get("from") or 0)
    cameras = shot.get("cameras")
    if isinstance(cameras, list):
        for camera in cameras:
            if not isinstance(camera, dict) or "to" not in camera:
                continue
            stop = int(camera.get("to") or 0)
            if stop == old_frames:
                camera["to"] = new_frames
            elif stop == start + old_frames:
                camera["to"] = start + new_frames
    camera_obj = shot.get("camera")
    if isinstance(camera_obj, dict) and isinstance(camera_obj.get("keyframes"), list):
        for frame in camera_obj["keyframes"]:
            if isinstance(frame, dict) and int(frame.get("frame") or 0) == old_frames:
                frame["frame"] = new_frames


def _shot_bounds(shot: Mapping[str, Any], fps: int) -> tuple[int, int]:
    start = int(shot.get("from", shot.get("start_frame", 0)) or 0)
    frames = int(shot.get("frames") or 0)
    if frames <= 0 and shot.get("duration"):
        frames = max(1, int(round(float(shot["duration"]) * fps)))
    return start, max(0, frames)


def auto_slice_start(stage: Mapping[str, Any], max_frames: int) -> int:
    """Skip a leading slate and start at the first shot that can fill the window.

    A stage shorter than ``max_frames`` stays at frame 0 and is extended by holding
    its last shot. That keeps both profiles at the same presented frame count.
    """
    total = int(stage.get("total_frames") or 0)
    if max_frames <= 0 or total <= max_frames:
        return 0
    shots = [shot for shot in stage.get("shots") or [] if isinstance(shot, dict)]
    for shot in shots:
        ident = str(shot.get("id") or "")
        _start, frames = _shot_bounds(shot, int(stage.get("fps") or 24))
        if "slate" in ident.lower():
            continue
        if frames >= max_frames:
            return _start
    for shot in shots:
        if "slate" not in str(shot.get("id") or "").lower():
            return int(shot.get("from") or 0)
    return 0


def slice_stage_for_benchmark(
    stage: Mapping[str, Any],
    *,
    max_frames: int,
    width: int,
    height: int,
    fps: int,
    asset_root: Path,
    start_frame: int = -1,
) -> dict[str, Any]:
    """Copy one stage down to a fixed frame count and resolution.

    The window is rebased to frame 0. When the source is shorter than
    ``max_frames``, the last shot is held so the player still presents that many
    frames. Paths that Godot resolves next to the stage file are made absolute.
    """
    sliced = _absolutize_assets(copy.deepcopy(dict(stage)), asset_root)
    source_total = int(sliced.get("total_frames") or 0)
    limit = int(max_frames) if max_frames > 0 else source_total
    if limit <= 0:
        raise ValueError("benchmark slice needs a positive frame count")
    origin = auto_slice_start(sliced, limit) if start_frame < 0 else max(0, int(start_frame))
    if source_total > 0:
        origin = min(origin, max(0, source_total - 1))
    kept: list[dict[str, Any]] = []
    for shot in sliced.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        abs_from, frames = _shot_bounds(shot, fps)
        abs_to = abs_from + frames
        if frames <= 0 or abs_to <= origin or abs_from >= origin + limit:
            continue
        visible_from = max(abs_from, origin)
        visible_to = min(abs_to, origin + limit)
        head_skip = visible_from - abs_from
        item = copy.deepcopy(shot)
        tail = frames - head_skip
        new_frames = visible_to - visible_from
        if head_skip:
            _rescale_shot_clock(item, frames, tail)
        if new_frames != tail:
            _rescale_shot_clock(item, tail, new_frames)
        item["from"] = visible_from - origin
        item["frames"] = new_frames
        kept.append(item)
    if not kept:
        raise ValueError("benchmark slice contains no shots")
    extended = False
    covered = max(int(shot["from"]) + int(shot["frames"]) for shot in kept)
    content_end = covered
    if covered < limit:
        last = kept[-1]
        old_frames = int(last["frames"])
        new_frames = limit - int(last["from"])
        _rescale_shot_clock(last, old_frames, new_frames)
        last["frames"] = new_frames
        extended = True
    sliced["shots"] = kept
    sliced["total_frames"] = limit
    sliced["width"] = int(width)
    sliced["height"] = int(height)
    sliced["fps"] = int(fps)
    sliced.pop("sample_frames", None)
    for key in ("actors", "props", "captions", "speech", "events", "intentional_holds"):
        if key in sliced:
            sliced[key] = _rebase_tree(sliced[key], origin, limit)
    if extended:
        for key in ("actors", "props", "captions", "speech", "events", "intentional_holds", "shots"):
            if key in sliced:
                _extend_intervals(sliced[key], content_end, limit)
    sliced["benchmark_slice"] = {
        "source_total_frames": source_total,
        "slice_start": origin,
        "frames": limit,
        "extended": extended,
        "shot_ids": [str(shot.get("id") or shot.get("beat_id") or "") for shot in kept],
    }
    return sliced


def read_godot_version(godot: Path) -> str:
    completed = subprocess.run(
        [str(godot), "--version"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    text = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    return text.splitlines()[0].strip() if text else ""


_CPU_RENDER_RE = re.compile(r"CPU render time:\s+([0-9.]+) seconds \(average:\s+([0-9.]+) ms/frame\)")
_GPU_RENDER_RE = re.compile(r"GPU render time:\s+([0-9.]+) seconds \(average:\s+([0-9.]+) ms/frame\)")


def _read_logs(log_dir: Path) -> str:
    chunks: list[str] = []
    for name in ("stdout.log", "stderr.log"):
        path = log_dir / name
        if path.is_file():
            chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def _movie_maker_timing(log_dir: Path) -> dict[str, float]:
    text = _read_logs(log_dir)
    timing: dict[str, float] = {}
    cpu = _CPU_RENDER_RE.search(text)
    gpu = _GPU_RENDER_RE.search(text)
    if cpu:
        timing["godot_cpu_sec"] = float(cpu.group(1))
        timing["godot_cpu_ms_per_frame"] = float(cpu.group(2))
    if gpu:
        timing["godot_gpu_sec"] = float(gpu.group(1))
        timing["godot_gpu_ms_per_frame"] = float(gpu.group(2))
    return timing


def _renderer_log_lines(log_dir: Path) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    pattern = re.compile(
        r"opengl|vulkan|lavapipe|llvmpipe|compatibility|angle|d3d|movie maker|render time|frames at",
        re.IGNORECASE,
    )
    for line in _read_logs(log_dir).splitlines():
        cleaned = " ".join(line.split())
        if not cleaned or len(cleaned) > 400 or not pattern.search(cleaned):
            continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        found.append(cleaned[:240])
        if len(found) >= 12:
            break
    return found


def _run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log_dir: Path,
    timeout_sec: float = 900.0,
) -> tuple[int, float, float]:
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = log_dir / "stdout.log"
    stderr_path = log_dir / "stderr.log"
    started = time.perf_counter()
    peak = 0.0
    with stdout_path.open("w", encoding="utf-8", errors="replace") as stdout, stderr_path.open(
        "w", encoding="utf-8", errors="replace"
    ) as stderr:
        process = subprocess.Popen(
            list(command),
            cwd=str(cwd),
            env=env,
            stdout=stdout,
            stderr=stderr,
        )
        while True:
            peak = max(peak, _tree_memory_mb(process.pid))
            code = process.poll()
            if code is not None:
                break
            if time.perf_counter() - started > timeout_sec:
                process.kill()
                process.wait(timeout=30)
                return -9, time.perf_counter() - started, peak
            time.sleep(0.25)
    elapsed = time.perf_counter() - started
    return int(code), elapsed, peak


def measure_godot_stage(
    stage_path: Path,
    work_dir: Path,
    *,
    godot: Path,
    width: int,
    height: int,
    fps: int,
    max_frames: int,
    start_frame: int = -1,
) -> dict[str, Any]:
    """Time one Godot stage at a fixed resolution. Cache counters stay absent when Godot does not report them."""
    work_dir.mkdir(parents=True, exist_ok=True)
    stage = _load_json(stage_path)
    sliced = slice_stage_for_benchmark(
        stage,
        max_frames=max_frames,
        width=width,
        height=height,
        fps=fps,
        asset_root=stage_path.resolve().parent,
        start_frame=start_frame,
    )
    frame_count = int(sliced["total_frames"])
    window = sliced.get("benchmark_slice") or {}
    sliced_path = work_dir / "stage3d.json"
    temporary = work_dir / "stage3d.json.tmp"
    temporary.write_text(json.dumps(sliced, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, sliced_path)
    movie = work_dir / "silent.avi"
    env = os.environ.copy()
    env["STAGE_JSON"] = sliced_path.resolve().as_posix()
    env["STAGE_RESULT_JSON"] = (work_dir / "stage-result.json").resolve().as_posix()
    env["STAGE_TELEMETRY_JSON"] = (work_dir / "qc_telemetry.json").resolve().as_posix()
    env.pop("STAGE_STILL_OUT", None)
    env.pop("STAGE_SAMPLE_FRAMES", None)
    command = godot_argv(
        godot,
        fps=fps,
        frame_count=frame_count,
        movie=movie,
        width=width,
        height=height,
    )
    code, wall, peak = _run_process(command, cwd=ROOT, env=env, log_dir=work_dir)
    result_path = work_dir / "stage-result.json"
    presented = frame_count
    elapsed = wall
    result_missing = True
    if result_path.is_file():
        try:
            result = _load_json(result_path)
        except (OSError, json.JSONDecodeError, ValueError):
            result = {}
        result_missing = not bool(result)
        if result.get("presented_frames"):
            presented = int(result["presented_frames"])
        if result.get("elapsed_sec"):
            elapsed = float(result["elapsed_sec"])
    failed = code != 0 or result_missing
    sample: dict[str, Any] = {
        "total_frames": presented,
        "requested_frames": frame_count,
        "elapsed_sec": elapsed,
        "wall_elapsed_sec": wall,
        "peak_memory_mb": peak,
        "output_fps": fps,
        "attempts": 1,
        "failures": 1 if failed else 0,
        "godot_returncode": code,
        "source_total_frames": int(window.get("source_total_frames") or stage.get("total_frames") or 0),
        "slice_start": int(window.get("slice_start") or 0),
        "shot_ids": list(window.get("shot_ids") or []),
        "extended": bool(window.get("extended")),
        "result_missing": result_missing,
        "renderer_log": _renderer_log_lines(work_dir),
        "movie_bytes": movie.stat().st_size if movie.is_file() else 0,
    }
    sample.update(_movie_maker_timing(work_dir))
    return sample


def run_benchmark(
    *,
    out_dir: Path,
    ledger_path: Path,
    budget_path: Path,
    dry_run: bool,
    width: int,
    height: int,
    fps: int = 24,
    baseline_stage: Path | None = None,
    cinematic_stage: Path | None = None,
    max_frames: int = DEFAULT_MAX_FRAMES,
    godot: Path | None = None,
    baseline_start: int = -1,
    cinematic_start: int = -1,
) -> dict[str, Any]:
    if width <= 0 or height <= 0:
        raise ValueError("benchmark resolution must be positive")
    if max_frames <= 0:
        raise ValueError("benchmark frame count must be positive")
    spend = read_api_spend(ledger_path, budget_path)
    spend = dict(spend)
    spend["new_fal_spend_usd"] = 0.0
    probe = probe_lavapipe()
    binary = godot or find_godot()
    godot_text = str(binary) if binary is not None else None
    if dry_run:
        report = build_benchmark_report(
            baseline=SYNTHETIC_SAMPLES["baseline"],
            cinematic=SYNTHETIC_SAMPLES["cinematic"],
            api_spend=spend,
            probe=probe,
            godot_bin=godot_text,
            width=width,
            height=height,
            mode="synthetic",
            godot_launched=False,
        )
    else:
        if baseline_stage is None or cinematic_stage is None:
            raise ValueError("a measured benchmark needs --baseline-stage and --cinematic-stage")
        if not baseline_stage.is_file():
            raise FileNotFoundError(f"baseline stage not found: {baseline_stage}")
        if not cinematic_stage.is_file():
            raise FileNotFoundError(f"cinematic stage not found: {cinematic_stage}")
        if binary is None:
            raise FileNotFoundError("Godot console executable not found; both profiles would use the same binary")
        version = read_godot_version(binary)
        if not version.startswith(REQUIRED_GODOT_VERSION):
            raise RuntimeError(
                f"benchmark requires Godot {REQUIRED_GODOT_VERSION}; got {version or 'unavailable'} from {binary}"
            )
        baseline_sample = measure_godot_stage(
            baseline_stage,
            out_dir / "baseline_run",
            godot=binary,
            width=width,
            height=height,
            fps=fps,
            max_frames=max_frames,
            start_frame=baseline_start,
        )
        cinematic_sample = measure_godot_stage(
            cinematic_stage,
            out_dir / "cinematic_run",
            godot=binary,
            width=width,
            height=height,
            fps=fps,
            max_frames=max_frames,
            start_frame=cinematic_start,
        )
        report = build_benchmark_report(
            baseline=baseline_sample,
            cinematic=cinematic_sample,
            api_spend=spend,
            probe=probe,
            godot_bin=str(binary),
            width=width,
            height=height,
            mode="godot",
            godot_launched=True,
        )
        report["godot_version"] = version
        report["sources"] = {
            "max_frames": max_frames,
            "baseline_stage": str(baseline_stage.resolve()),
            "cinematic_stage": str(cinematic_stage.resolve()),
            "baseline_slice_start": baseline_sample.get("slice_start"),
            "cinematic_slice_start": cinematic_sample.get("slice_start"),
            "baseline_source_frames": baseline_sample.get("source_total_frames"),
            "cinematic_source_frames": cinematic_sample.get("source_total_frames"),
            "baseline_shot_ids": baseline_sample.get("shot_ids"),
            "cinematic_shot_ids": cinematic_sample.get("shot_ids"),
            "baseline_extended": baseline_sample.get("extended"),
            "cinematic_extended": cinematic_sample.get("extended"),
            "baseline_movie_bytes": baseline_sample.get("movie_bytes"),
            "cinematic_movie_bytes": cinematic_sample.get("movie_bytes"),
            "baseline_wall_sec": baseline_sample.get("wall_elapsed_sec"),
            "cinematic_wall_sec": cinematic_sample.get("wall_elapsed_sec"),
            "note": (
                "The M6 window skips a leading slate and uses the first non-slate shot "
                "long enough to fill the frame count. The cinematic golden frame is shorter "
                "than that count, so its last shot is held until both profiles present the same number of frames."
                if cinematic_sample.get("extended")
                else "Both profiles use a rebased frame window of the same length."
            ),
        }
    write_benchmark_outputs(report, out_dir)
    return report


def _measured_problems(report: Mapping[str, Any], max_frames: int) -> list[str]:
    if report.get("mode") != "godot":
        return []
    problems: list[str] = []
    for name in ("baseline", "cinematic"):
        block = report.get(name) or {}
        if int(block.get("godot_returncode") or 0) != 0:
            problems.append(f"{name} Godot exit {block.get('godot_returncode')}")
        if block.get("result_missing"):
            problems.append(f"{name} did not write stage-result.json")
        if int(block.get("total_frames") or 0) != int(max_frames):
            problems.append(f"{name} presented {block.get('total_frames')} frames, expected {max_frames}")
        if int(block.get("requested_frames") or 0) not in (0, int(max_frames)):
            problems.append(f"{name} requested {block.get('requested_frames')} frames, expected {max_frames}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark baseline vs cinematic at one resolution on one Godot binary.")
    parser.add_argument("--dry-run", action="store_true", help="write synthetic telemetry instead of launching Godot")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--budget", type=Path, default=DEFAULT_BUDGET)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--baseline-stage", type=Path, default=DEFAULT_BASELINE_STAGE)
    parser.add_argument("--cinematic-stage", type=Path, default=DEFAULT_CINEMATIC_STAGE)
    parser.add_argument("--max-frames", type=int, default=DEFAULT_MAX_FRAMES)
    parser.add_argument("--baseline-start", type=int, default=-1, help="source frame to start the baseline window; -1 skips a leading slate")
    parser.add_argument("--cinematic-start", type=int, default=-1, help="source frame to start the cinematic window; -1 holds a short stage")
    args = parser.parse_args(argv)
    try:
        report = run_benchmark(
            out_dir=args.out_dir,
            ledger_path=args.ledger,
            budget_path=args.budget,
            dry_run=args.dry_run,
            width=args.width,
            height=args.height,
            fps=args.fps,
            baseline_stage=args.baseline_stage,
            cinematic_stage=args.cinematic_stage,
            max_frames=args.max_frames,
            baseline_start=args.baseline_start,
            cinematic_start=args.cinematic_start,
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Wrote {args.out_dir / REPORT_JSON}")
    print(f"Wrote {args.out_dir / REPORT_MD}")
    print(f"Mode: {report['mode']}")
    problems = _measured_problems(report, args.max_frames)
    if problems:
        print("; ".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
