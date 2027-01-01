"""Turnkey bundle export/import for zero-cost Google Colab IndexTTS-2.5 batch synthesis."""
from __future__ import annotations

import json
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .dialogue import _pick_fallback_ref
from .schema import ShotPlan
from .voice import display_text


def _get_ffmpeg(ffmpeg: str | None = None) -> str:
    if ffmpeg:
        return ffmpeg
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _target_raw_filename(shot_id: str, line_index: int, *, is_native: bool) -> str:
    if is_native:
        return f"{shot_id}_{line_index:02d}.indextts.raw.wav"
    return f"{shot_id}_{line_index:02d}.indextts.a1.raw.wav"


def export_tts_bundle(
    out_dir: Path,
    zip_path: Path,
    *,
    plan_path: Path | None = None,
    include_all_native: bool = False,
) -> dict[str, Any]:
    """Pack dialogue lines needing TTS + speaker reference WAVs into a Colab-ready ZIP."""
    out_dir = Path(out_dir)
    zip_path = Path(zip_path)
    pp = Path(plan_path) if plan_path else out_dir / "plan.json"
    if not pp.is_file():
        raise FileNotFoundError(f"plan.json not found: {pp}")
    plan = ShotPlan.from_dict(json.loads(pp.read_text(encoding="utf-8")))

    vr_path = out_dir / "voice_report.json"
    voice_report: dict[str, Any] = {}
    if vr_path.is_file():
        try:
            voice_report = json.loads(vr_path.read_text(encoding="utf-8"))
        except Exception:
            voice_report = {}

    native_decisions: dict[str, str] = {}
    for row in voice_report.get("lines") or []:
        if row.get("kind") == "native" and row.get("shot_id"):
            native_decisions[str(row["shot_id"])] = str(row.get("decision") or "")

    raw_refs = voice_report.get("speaker_refs") or {}
    jobs: list[dict[str, Any]] = []
    speakers_needed: set[str] = set()

    for shot in plan.shots:
        for li, line in enumerate(shot.dialogue):
            if shot.native_dialogue:
                dec = native_decisions.get(shot.id, "")
                if not include_all_native and dec not in ("redub", "no_native_speech"):
                    continue
                kind = dec if dec in ("redub", "no_native_speech") else "native"
                target_fn = _target_raw_filename(shot.id, li, is_native=True)
            else:
                kind = "vo" if line.vo else "offscreen"
                target_fn = _target_raw_filename(shot.id, li, is_native=False)

            spk = str(line.speaker or "narrator")
            speakers_needed.add(spk)
            jobs.append({
                "shot_id": shot.id,
                "line_index": li,
                "speaker": spk,
                "text": line.text,
                "clean_text": display_text(line.text),
                "lang": plan.language,
                "emotion_prompt": (line.style or "").strip(),
                "vo": bool(line.vo),
                "kind": kind,
                "ref_path": f"refs/{spk}.wav",
                "target_filename": target_fn,
            })

    ref_files: dict[str, Path] = {}
    missing_refs: list[str] = []
    for spk in sorted(speakers_needed):
        cand: Path | None = None
        vr_ref = raw_refs.get(spk)
        if vr_ref:
            p = Path(vr_ref)
            if not p.is_file():
                p_rel = out_dir.parent.parent / vr_ref
                if p_rel.is_file():
                    p = p_rel
            if p.is_file() and p.stat().st_size > 1000:
                cand = p
        if cand is None:
            for alt in (
                out_dir / "voice_refs" / f"{spk}.wav",
                out_dir / "bible_shared" / "voice_refs" / f"{spk}.wav",
            ):
                if alt.is_file() and alt.stat().st_size > 1000:
                    cand = alt
                    break
        if cand is None:
            cand = _pick_fallback_ref(spk, out_dir)
        if cand is None:
            missing_refs.append(spk)
        else:
            ref_files[spk] = cand

    manifest = {
        "version": 1,
        "language": plan.language,
        "source_out_dir": str(out_dir),
        "job_count": len(jobs),
        "speakers": sorted(ref_files.keys()),
        "missing_refs": missing_refs,
        "jobs": jobs,
    }

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("jobs.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        for spk, rp in ref_files.items():
            zf.write(rp, arcname=f"refs/{spk}.wav")

    return {
        "zip_path": str(zip_path),
        "job_count": len(jobs),
        "refs": {k: str(v) for k, v in ref_files.items()},
        "missing_refs": missing_refs,
        "target_filenames": [j["target_filename"] for j in jobs],
    }


def import_tts_bundle(
    zip_path: Path,
    out_dir: Path,
    *,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Extract Colab-synthesized WAVs into out_dir/voice/ as 48 kHz stereo PCM WAVs."""
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise FileNotFoundError(f"TTS output ZIP not found: {zip_path}")
    out_dir = Path(out_dir)
    voice_dir = out_dir / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    ff = _get_ffmpeg(ffmpeg)

    imported: list[str] = []
    skipped: list[str] = []
    with tempfile.TemporaryDirectory(prefix="anime_colab_tts_") as td:
        tdp = Path(td)
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = [
                n for n in zf.namelist()
                if n.lower().endswith(".wav") and not n.startswith("__MACOSX/")
            ]
            for name in sorted(members):
                norm = name.replace("\\", "/")
                if norm.startswith("outputs/"):
                    fname = Path(norm[len("outputs/"):]).name
                elif "/" not in norm:
                    fname = norm
                else:
                    # Ignore refs/ or unrelated subdirectories inside a ZIP.
                    skipped.append(name)
                    continue
                if not fname or fname.startswith("."):
                    skipped.append(name)
                    continue
                raw_extract = tdp / fname
                data = zf.read(name)
                if len(data) <= 1000:
                    skipped.append(name)
                    continue
                raw_extract.write_bytes(data)
                dst = voice_dir / fname
                proc = subprocess.run(
                    [
                        ff, "-y", "-nostdin",
                        "-i", str(raw_extract),
                        "-ar", "48000", "-ac", "2",
                        "-sample_fmt", "s16",
                        str(dst),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=120,
                )
                if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size <= 1000:
                    raise RuntimeError(
                        f"ffmpeg convert failed for {name}: {proc.stderr.decode('utf-8', 'replace')[-400:]}"
                    )
                imported.append(str(dst))

    return {
        "zip_path": str(zip_path),
        "imported_count": len(imported),
        "imported": imported,
        "skipped": skipped,
    }
