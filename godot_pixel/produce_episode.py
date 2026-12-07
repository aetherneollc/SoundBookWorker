#!/usr/bin/env python3
"""Prepare a Godot Pixel episode, render when Godot is on PATH, then run offline QC."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GODOT_PIXEL = Path(__file__).resolve().parent


def has_speech(doc: dict) -> bool:
    if str(doc.get("intro_tts_text") or "").strip():
        return True
    for track in doc.get("audio_tracks") or []:
        if isinstance(track, dict) and str(track.get("tts_text") or "").strip():
            return True
    return False


def find_optional_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        return None
    try:
        return get_ffmpeg_exe()
    except Exception:
        return None


def find_optional_godot() -> str | None:
    override = os.environ.get("GODOT_BIN", "").strip()
    if override and Path(override).is_file():
        return override
    names = ("godot_console", "godot", "godot4") if os.name == "nt" else ("godot4", "godot")
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def produce(manifest: Path, out_dir: Path) -> dict:
    manifest = manifest.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = json.loads(manifest.read_text(encoding="utf-8"))
    engine = str(doc.get("tts_engine") or "").strip().lower()
    if engine in ("edge", "moss"):
        if has_speech(doc):
            subprocess.run(
                [sys.executable, str(ROOT / "renderer" / "synthesize.py"), str(manifest)],
                cwd=str(manifest.parent),
                check=True,
            )
        else:
            print("Manifest has no speech lines; skipping TTS.")
    stage_path = out_dir / "pixel_stage.json"
    subprocess.run(
        [sys.executable, str(ROOT / "renderer" / "prepare_pixel_story.py"), str(manifest), str(stage_path)],
        cwd=str(ROOT),
        check=True,
    )
    qc_path = out_dir / "qc.json"
    godot = find_optional_godot()
    if godot:
        aspect = str(doc.get("orientation") or "landscape")
        subprocess.run(
            [
                sys.executable,
                str(GODOT_PIXEL / "render_pixel_story.py"),
                str(stage_path),
                str(out_dir / "output.mp4"),
                "--aspect",
                aspect,
                "--godot",
                godot,
                "--qc",
                str(qc_path),
            ],
            cwd=str(ROOT),
            check=True,
        )
    else:
        print(f"Godot was not run. Validated pixel_stage.json is at {stage_path}")
    if str(GODOT_PIXEL) not in sys.path:
        sys.path.insert(0, str(GODOT_PIXEL))
    from qc.auto_qc import strict_offline_qc

    video = out_dir / "output.mp4"
    report = strict_offline_qc(
        out_dir,
        qc_path,
        video_path=video if video.is_file() else None,
        ffmpeg=find_optional_ffmpeg(),
    )
    print(json.dumps({
        "ok": report.get("ok"),
        "failed_shot_ids": report.get("failed_shot_ids") or [],
        "blockers": report.get("blockers") or [],
        "warnings": report.get("warnings") or [],
        "video_qc": report.get("video_qc"),
        "issues": report.get("issues") or [],
        "notes": report.get("notes") or [],
    }, ensure_ascii=False, indent=2))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = produce(args.manifest, args.out)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
