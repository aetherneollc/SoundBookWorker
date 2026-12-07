#!/usr/bin/env python3
"""Stage 7 M3-2: compile and prove a real 600s / 14400-frame episode.

Runs the SoundBookCF manifest exporter, prepares the stage through
prepare_pixel_story / pixel_stage_v2, then does the production render,
a one-shot cache re-render, and an interruption resume.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

GODOT_PIXEL = Path(__file__).resolve().parent
WORKER = GODOT_PIXEL.parent
CF = WORKER.parent / "SoundBookCF"
OUT = GODOT_PIXEL / "output" / "stage7" / "m3" / "episode_10min"
EXPORT = CF / "scripts" / "export_stage7_10min_manifest.mjs"


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(WORKER)
    return env


def _run(cmd: list[str], cwd: Path, label: str) -> tuple[float, str]:
    started = time.perf_counter()
    print(f"[{label}] {' '.join(cmd)}", flush=True)
    completed = subprocess.run(cmd, cwd=cwd, env=_env(), text=True, encoding="utf-8", errors="replace")
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise SystemExit(f"{label} failed with exit {completed.returncode} after {elapsed:.1f}s")
    print(f"[{label}] {elapsed:.1f}s", flush=True)
    return elapsed, ""


def export_manifest(path: Path) -> dict:
    node = shutil.which("node") or "node"
    _run(
        [node, "--experimental-strip-types", str(EXPORT), str(path)],
        CF,
        "export-manifest",
    )
    return json.loads(path.read_text(encoding="utf-8"))


def compile_stage(manifest_path: Path, stage_path: Path) -> dict:
    if str(WORKER) not in sys.path:
        sys.path.insert(0, str(WORKER))
    os.environ["PYTHONPATH"] = str(WORKER)
    from renderer.prepare_pixel_story import build_pixel_stage

    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    started = time.perf_counter()
    stage = build_pixel_stage(doc, manifest_path.resolve().parent, None, stage_path)
    for shot in stage.get("shots") or []:
        drive = shot.get("drive_fpv")
        if isinstance(drive, dict) and drive.get("mode") == "car_fpv":
            drive["head_turn_demo"] = True
    captions = []
    for shot, raw in zip(stage.get("shots") or [], doc.get("shots") or []):
        text = str(raw.get("caption") or "").strip()
        if not text:
            continue
        captions.append({
            "start_frame": shot["start_frame"],
            "end_frame": shot["end_frame"],
            "text": text,
            "kind": "story",
        })
    stage["captions"] = captions
    stage["title"] = doc.get("title")
    stage_path.write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")
    print(f"[compile] {time.perf_counter() - started:.1f}s frames={stage.get('total_frames')} shots={len(stage.get('shots') or [])}", flush=True)
    return stage


def render(stage_path: Path, output: Path, cache: Path, qc: Path) -> tuple[float, dict]:
    cmd = [
        sys.executable,
        str(GODOT_PIXEL / "render_pixel_story.py"),
        str(stage_path),
        str(output),
        "--aspect", "landscape",
        "--mode", "production",
        "--shot-cache", str(cache),
        "--qc", str(qc),
    ]
    started = time.perf_counter()
    print(f"[render] {output.name}", flush=True)
    completed = subprocess.run(cmd, cwd=GODOT_PIXEL, env=_env())
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise SystemExit(f"render {output.name} failed with exit {completed.returncode} after {elapsed:.1f}s")
    report = json.loads(qc.read_text(encoding="utf-8"))
    print(
        f"[render] {output.name} wall={elapsed:.1f}s hits={report.get('cache_hits')} misses={report.get('cache_misses')}",
        flush=True,
    )
    return elapsed, report


def edit_mid_shot(stage: dict) -> dict:
    edited = json.loads(json.dumps(stage))
    shot = next(item for item in edited["shots"] if item.get("id") == "S035")
    landscape = shot["camera"]["landscape"]
    portrait = shot["camera"]["portrait"]
    landscape["y"] = int(landscape["y"]) - 12
    portrait["x"] = int(portrait["x"]) + 8
    replaced = False
    for cue in edited.get("captions") or []:
        if cue.get("start_frame") == shot["start_frame"]:
            cue["text"] = "第二座龙门架从酸雨里冲出来。镜头抬高了一寸。"
            replaced = True
            break
    if not replaced:
        raise SystemExit("S035 caption was not found")
    return edited


def interrupt_cache(cache: Path, stage: dict) -> list[str]:
    index_path = cache / "cache_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    last_ids = [shot["id"] for shot in stage["shots"][-3:]]
    removed = []
    for shot_id in last_ids:
        entry = index.get(shot_id) or {}
        name = entry.get("file")
        if not name:
            raise SystemExit(f"cache index has no file for {shot_id}")
        target = cache / str(name)
        if target.is_file():
            target.unlink()
            removed.append(target.name)
        else:
            raise SystemExit(f"missing cached shot {target}")
    index_path.unlink()
    return removed


def audit(stage_path: Path, video: Path, qc: Path) -> dict:
    if str(GODOT_PIXEL) not in sys.path:
        sys.path.insert(0, str(GODOT_PIXEL))
    from qc.auto_qc import audit_rendered_video, strict_offline_qc
    from render_night_stop import find_ffmpeg

    ffmpeg = find_ffmpeg()
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    video_qc = audit_rendered_video(video, stage, ffmpeg)
    offline = strict_offline_qc(stage_path.parent, qc, video, ffmpeg)
    return {"audit_rendered_video": video_qc, "strict_offline_qc": offline}


def contact_sheet(video: Path, target: Path, total_frames: int) -> None:
    from render_night_stop import find_ffmpeg

    ffmpeg = find_ffmpeg()
    frames = [round(i / 15 * 0.99 * (total_frames - 1)) for i in range(16)]
    select = "+".join(f"eq(n,{frame})" for frame in frames)
    vf = f"select='{select}',scale=320:180,tile=4x4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf", vf, "-frames:v", "1", str(target)],
        check=True,
    )


def _cache_fields(report: dict) -> dict:
    return {
        "wall_clock_seconds": report.get("_wall_clock_seconds"),
        "render_seconds": report.get("render_seconds"),
        "cache_hits": report.get("cache_hits"),
        "cache_misses": report.get("cache_misses"),
        "frames": report.get("frames"),
        "rerendered_shots": report.get("rerendered_shots"),
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest_path = OUT / "cf_manifest.json"
    stage_path = OUT / "stage.json"
    cache = OUT / "shot_cache"
    manifest = export_manifest(manifest_path)
    stage = compile_stage(manifest_path, stage_path)
    total = int(stage["total_frames"])
    shots = stage["shots"]
    if total != 14400:
        raise SystemExit(f"total_frames {total} != 14400")
    if len(shots) != 120:
        raise SystemExit(f"shot count {len(shots)} != 120")
    through = sys.argv[1] if len(sys.argv) > 1 else "all"
    if through == "compile":
        print(json.dumps({"total_frames": total, "shots": len(shots), "stage": str(stage_path)}, ensure_ascii=False))
        return

    full_wall, full_qc = render(stage_path, OUT / "episode_10min.mp4", cache, OUT / "qc_full.json")
    full_qc["_wall_clock_seconds"] = round(full_wall, 2)
    full_audit = audit(stage_path, OUT / "episode_10min.mp4", OUT / "qc_full.json")

    edited = edit_mid_shot(stage)
    edited_path = OUT / "stage_edited.json"
    edited_path.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")
    edit_wall, edit_qc = render(edited_path, OUT / "episode_10min_edited.mp4", cache, OUT / "qc_edited.json")
    edit_qc["_wall_clock_seconds"] = round(edit_wall, 2)
    edit_audit = audit(edited_path, OUT / "episode_10min_edited.mp4", OUT / "qc_edited.json")

    removed = interrupt_cache(cache, stage)
    resume_wall, resume_qc = render(stage_path, OUT / "episode_10min_resumed.mp4", cache, OUT / "qc_resumed.json")
    resume_qc["_wall_clock_seconds"] = round(resume_wall, 2)
    resume_audit = audit(stage_path, OUT / "episode_10min_resumed.mp4", OUT / "qc_resumed.json")

    contact_sheet(OUT / "episode_10min.mp4", OUT / "contact_16.png", total)
    report = {
        "manifest_source": "SoundBookCF scripts/export_stage7_10min_manifest.mjs via planPixelTiming(600), directPixelScenes, mergePixelManifest",
        "title": manifest.get("title"),
        "theme_id": manifest.get("theme_id"),
        "pixel_timing": manifest.get("pixel_timing"),
        "total_shots": len(shots),
        "total_frames": total,
        "seconds": total / 24,
        "paths": {
            "cf_manifest": str(manifest_path),
            "stage": str(stage_path),
            "stage_edited": str(edited_path),
            "episode": str(OUT / "episode_10min.mp4"),
            "episode_edited": str(OUT / "episode_10min_edited.mp4"),
            "episode_resumed": str(OUT / "episode_10min_resumed.mp4"),
            "contact_sheet": str(OUT / "contact_16.png"),
            "shot_cache": str(cache),
        },
        "full_render": _cache_fields(full_qc),
        "partial_rerender": {
            **_cache_fields(edit_qc),
            "edited_shot": "S035",
            "edit": "landscape camera y -12, portrait camera x +8, caption rewritten; exit world state untouched",
        },
        "interruption_resume": {
            **_cache_fields(resume_qc),
            "removed_cached_shots": removed,
        },
        "strict_offline_qc": {
            "full": full_audit["strict_offline_qc"],
            "edited": edit_audit["strict_offline_qc"],
            "resumed": resume_audit["strict_offline_qc"],
        },
        "audit_rendered_video": {
            "full": full_audit["audit_rendered_video"],
            "edited": edit_audit["audit_rendered_video"],
            "resumed": resume_audit["audit_rendered_video"],
        },
    }
    (OUT / "production_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "shots": len(shots),
        "frames": total,
        "full": _cache_fields(full_qc),
        "partial": _cache_fields(edit_qc),
        "resume": _cache_fields(resume_qc),
        "full_ok": full_audit["audit_rendered_video"].get("ok"),
        "offline_ok": full_audit["strict_offline_qc"].get("ok"),
    }, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
