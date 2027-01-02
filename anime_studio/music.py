"""Music generation via Lyria (with Openverse/ambience fallback) and scene fitting."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .gemini import GeminiClient, MusicUnavailable
from .schema import ShotPlan
from .state import AssetRecord, StateStore


def _fit_music_to_duration(ffmpeg: str, src: Path, dst: Path, duration_s: float) -> None:
    dur = max(2.0, float(duration_s))
    fade_out_st = max(0.2, dur - 1.5)
    af = f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_st:.3f}:d=1.5"
    dst.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin", "-stream_loop", "-1", "-i", str(src),
            "-t", f"{dur:.3f}", "-af", af,
            "-ar", "48000", "-ac", "2", str(dst),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Music fit ffmpeg failed: {proc.stderr.decode('utf-8', 'replace')[-800:]}")


def generate_music_beds(
    *,
    plan: ShotPlan,
    music_dir: Path,
    gemini: GeminiClient,
    state: StateStore,
    ffmpeg: str,
    provider: str = "lyria",
) -> dict[int, Path]:
    music_dir.mkdir(parents=True, exist_ok=True)
    scene_durs: dict[int, float] = {}
    scene_cues: dict[int, str] = {}
    for s in plan.shots:
        scene_durs[s.scene] = scene_durs.get(s.scene, 0.0) + s.duration_s
        if s.scene not in scene_cues and s.music_cue:
            scene_cues[s.scene] = s.music_cue
    for k, v in plan.scene_music_cues.items():
        try:
            scene_cues[int(k)] = v
        except ValueError:
            pass

    tracks: dict[int, Path] = {}
    for scene_no in sorted(scene_durs):
        cue = scene_cues.get(scene_no, "").strip()
        if not cue:
            continue
        asset_id = f"music:s{scene_no:02d}"
        fitted = music_dir / f"scene_{scene_no:02d}.wav"
        if state.is_done(asset_id, require_local=True):
            tracks[scene_no] = fitted
            continue
        if provider != "lyria":
            continue
        raw = music_dir / f"scene_{scene_no:02d}_raw.mp3"
        try:
            actual_raw = gemini.music(cue, seconds=max(30.0, scene_durs[scene_no]), out_path=raw)
            _fit_music_to_duration(ffmpeg, actual_raw, fitted, scene_durs[scene_no])
            model_used = gemini.last_backend or "lyria"
            state.put(asset_id, AssetRecord(status="done", local_path=str(fitted), model=model_used, prompt=cue))
            print(f"[music] scene {scene_no}: generated {fitted.name} ({model_used})", flush=True)
            tracks[scene_no] = fitted
        except MusicUnavailable as exc:
            print(f"[music] {exc}", flush=True)
            return tracks
        except Exception as exc:
            print(f"[music] Lyria failed on scene {scene_no}: {exc}; continuing without score bed", flush=True)
            state.put(asset_id, AssetRecord(status="failed", error=str(exc), prompt=cue))
    return tracks
