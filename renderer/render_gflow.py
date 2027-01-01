#!/usr/bin/env python3
"""Render an episode manifest using Google Flow's free ``veo-lite`` video model via MCP.

Usage:
    python renderer/render_gflow.py <manifest.json> <output.mp4> [--cache-dir gflow_cache]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from renderer.gflow_client import (
        DEFAULT_GFLOW_MODEL,
        GFlowClient,
        resolve_media_to_local,
        snap_veo_lite_duration,
    )
    from renderer.mux import ffmpeg_executable, mux
except ImportError:  # pragma: no cover - direct script execution from repo root
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from gflow_client import (
        DEFAULT_GFLOW_MODEL,
        GFlowClient,
        resolve_media_to_local,
        snap_veo_lite_duration,
    )
    from mux import ffmpeg_executable, mux


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "")[-3000:]
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd[:6])}...\n{detail}")


def _shot_prompt(shot: dict[str, Any], index: int) -> str:
    for key in ("prompt", "description", "camera"):
        val = str(shot.get(key) or "").strip()
        if val:
            return val
    return f"Scene {shot.get('scene_number', index + 1)}, cinematic animated shot"


def _shot_cache_key(model: str, aspect: str, veo_duration: int, prompt: str) -> str:
    payload = f"{model}|{aspect}|{veo_duration}|{prompt}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:24]


def _normalize_clip(
    ffmpeg: str,
    src: Path,
    dst: Path,
    *,
    width: int,
    height: int,
    fps: int,
    target_duration: float,
) -> None:
    """Scale/center-crop, set FPS, strip clip audio, and match exact shot duration."""
    dur = max(0.5, float(target_duration))
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={fps},format=yuv420p"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-stream_loop",
        "-1",
        "-i",
        str(src),
        "-t",
        f"{dur:.3f}",
        "-vf",
        vf,
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        str(dst),
    ]
    _run(cmd)


def _concat_clips(ffmpeg: str, clips: list[Path], out_path: Path, work_dir: Path) -> None:
    list_file = work_dir / "concat.txt"
    lines = []
    for clip in clips:
        escaped = clip.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        str(out_path),
    ]
    _run(cmd)


def _stage_audio_entries(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    raw_tracks = manifest.get("audio_tracks") or []
    if isinstance(raw_tracks, list):
        for track in raw_tracks:
            if not isinstance(track, dict):
                continue
            file_path = track.get("file") or track.get("src")
            if not isinstance(file_path, str) or not file_path.strip():
                continue
            entries.append(
                {
                    "file": file_path,
                    "start_ms": int(float(track.get("start_ms") or 0)),
                    "volume": float(track.get("volume", 1.0)),
                    "loop": bool(track.get("loop")),
                }
            )
    if not entries and isinstance(manifest.get("audio"), dict):
        file_path = manifest["audio"].get("file") or manifest["audio"].get("src")
        if isinstance(file_path, str) and file_path.strip():
            entries.append({"file": file_path, "start_ms": 0, "volume": 1.0, "loop": False})
    return entries


def render_gflow_manifest(
    manifest: dict[str, Any],
    output_path: Path,
    *,
    client: Any = None,
    cache_dir: Path | None = None,
    ffmpeg: str | None = None,
    s3_client: Any = None,
    r2_bucket: str | None = None,
) -> Path:
    """Generate/fetch every shot clip via gflow, normalize, concat, and mux audio."""
    shots = manifest.get("shots") or []
    if not isinstance(shots, list) or not shots:
        raise ValueError("Manifest must contain a non-empty shots list")

    width = int(manifest.get("width") or 1280)
    height = int(manifest.get("height") or 720)
    fps = int(manifest.get("fps") or 24)
    aspect = "9:16" if height > width else "16:9"

    gflow_cfg = manifest.get("gflow") if isinstance(manifest.get("gflow"), dict) else {}
    model = str(gflow_cfg.get("model") or DEFAULT_GFLOW_MODEL).strip() or DEFAULT_GFLOW_MODEL
    max_credits = max(0, int(gflow_cfg.get("max_credits", 0)))

    binary = ffmpeg or ffmpeg_executable()
    gflow = client if client is not None else GFlowClient()
    cache_root = Path(cache_dir) if cache_dir is not None else Path("gflow_cache")
    cache_root.mkdir(parents=True, exist_ok=True)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    total_duration = 0.0
    with tempfile.TemporaryDirectory(prefix="gflow_render_") as tmp:
        work_dir = Path(tmp)
        normalized_clips: list[Path] = []

        for idx, shot in enumerate(shots):
            if not isinstance(shot, dict):
                continue
            target_duration = max(0.5, float(shot.get("duration") or 6.0))
            veo_duration = snap_veo_lite_duration(target_duration) if "lite" in model else int(round(target_duration))
            prompt = _shot_prompt(shot, idx)
            key = _shot_cache_key(model, aspect, veo_duration, prompt)
            raw_clip = cache_root / f"{key}.mp4"

            if not raw_clip.is_file() or raw_clip.stat().st_size == 0:
                print(
                    f"[gflow] Shot {idx + 1}/{len(shots)}: model={model} aspect={aspect} "
                    f"dur={veo_duration}s (target {target_duration:.2f}s)",
                    flush=True,
                )
                result = gflow.generate_video(
                    prompt,
                    aspect=aspect,
                    duration=veo_duration,
                    model=model,
                    max_credits=max_credits,
                    mode="t2v",
                )
                resolve_media_to_local(
                    result,
                    raw_clip,
                    s3_client=s3_client,
                    r2_bucket=r2_bucket,
                )
            else:
                print(f"[gflow] Shot {idx + 1}/{len(shots)}: cache hit {raw_clip.name}", flush=True)

            norm_clip = work_dir / f"shot_{idx:04d}.mp4"
            _normalize_clip(
                binary,
                raw_clip,
                norm_clip,
                width=width,
                height=height,
                fps=fps,
                target_duration=target_duration,
            )
            normalized_clips.append(norm_clip)
            total_duration += target_duration

        if not normalized_clips:
            raise ValueError("No valid shots found in manifest")

        silent_video = work_dir / "silent.mp4"
        _concat_clips(binary, normalized_clips, silent_video, work_dir)

        stage_path = work_dir / "stage.json"
        stage_doc = {
            "fps": fps,
            "total_frames": max(1, int(round(total_duration * fps))),
            "audio": _stage_audio_entries(manifest),
        }
        stage_path.write_text(json.dumps(stage_doc, ensure_ascii=False), encoding="utf-8")
        mux(silent_video, stage_path, output, ffmpeg=binary)

    return output


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Render a manifest with gflow veo-lite")
    parser.add_argument("manifest", help="Path to manifest.json")
    parser.add_argument("output", help="Path to output MP4")
    parser.add_argument("--cache-dir", default="gflow_cache", help="Directory for cached shot clips")
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("manifest.json root must be an object")

    render_gflow_manifest(
        manifest,
        Path(args.output),
        cache_dir=Path(args.cache_dir),
    )


if __name__ == "__main__":
    main()
