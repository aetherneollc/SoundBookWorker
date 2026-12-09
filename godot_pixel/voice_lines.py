#!/usr/bin/env python3
"""Spoken lines for a pixel film: text in, one WAV per line and its length out.

The director times every shot to the line spoken over it, so the lines are synthesized before
anything is staged. Synthesis is the worker's own renderer/synthesize.py (local MOSS-TTS-Nano, or
Edge), run on a throwaway manifest; finished lines are cached by engine, voice and text.

    engine "moss"  local MOSS-TTS-Nano. Needs MOSS_REPO, or a moss-tts-nano folder next to the repos.
    engine "edge"  Microsoft Edge neural voices over the network.
    engine "none"  no audio: lengths are estimated from the text, for layout runs and tests.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKER = ROOT.parent
CACHE = ROOT / ".cache" / "voice"
DEFAULT_VOICE = {"zh": "Weiguo", "en": "Nathan", "ja": "Saki", "ko": "Junhao"}


def estimate_seconds(text: str, language: str = "zh") -> float:
    """Reading time of a line when no voice is synthesized."""
    spoken = [ch for ch in text if ch.isalnum()]
    pauses = sum(text.count(mark) for mark in "，。！？、；：…,.!?;:")
    per_unit = 0.17 if language in {"zh", "ja", "ko"} else 0.07
    return max(0.9, len(spoken) * per_unit + pauses * 0.15)


def _moss_repo() -> Path | None:
    named = os.environ.get("MOSS_REPO", "").strip()
    for candidate in ([Path(named)] if named else []) + [WORKER / "moss-tts-nano", WORKER.parent / "moss-tts-nano",
                                                         WORKER.parent.parent / "moss-tts-nano"]:
        if (candidate / "models").is_dir():
            return candidate.resolve()
    return None


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def join_wavs(files: list[Path], out: Path, gap_seconds: float = 0.12) -> Path:
    """One WAV out of several of the same format, with a short breath between them."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(files[0]), "rb") as first:
        params = first.getparams()
    silence = b"\0" * (int(params.framerate * gap_seconds) * params.sampwidth * params.nchannels)
    with wave.open(str(out), "wb") as joined:
        joined.setparams(params)
        for index, path in enumerate(files):
            with wave.open(str(path), "rb") as part:
                if (part.getnchannels(), part.getsampwidth(), part.getframerate()) != (
                        params.nchannels, params.sampwidth, params.framerate):
                    raise RuntimeError(f"voice files differ in format: {path.name}")
                if index:
                    joined.writeframes(silence)
                joined.writeframes(part.readframes(part.getnframes()))
    return out


def _key(engine: str, language: str, voice: str, text: str) -> str:
    return hashlib.sha256(json.dumps(["v2", engine, language, voice, text], ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def speak(lines: list[dict], *, language: str = "zh", engine: str = "moss") -> str:
    """Give every line (a dict with "text" and optionally "voice") its "seconds", and a "file" when
    a voice was synthesized. Returns the engine actually used: an engine that cannot run here
    falls back to "none" with a note on stderr, so a layout run never dies for want of a voice."""
    default = DEFAULT_VOICE.get(language, "Weiguo")
    for line in lines:
        line.setdefault("voice", default)
    if engine == "moss" and _moss_repo() is None:
        print("voice: MOSS-TTS-Nano was not found (set MOSS_REPO); lines are timed without audio", file=sys.stderr)
        engine = "none"
    if engine == "none":
        for line in lines:
            line["seconds"] = estimate_seconds(line["text"], language)
        return engine

    CACHE.mkdir(parents=True, exist_ok=True)
    missing = []
    for line in lines:
        cached = CACHE / f"{_key(engine, language, line['voice'], line['text'])}.wav"
        if cached.is_file() and cached.stat().st_size > 4096:
            line["file"], line["seconds"] = cached, wav_seconds(cached)
        else:
            missing.append((line, cached))
    if missing:
        work = CACHE / "_work"
        work.mkdir(parents=True, exist_ok=True)
        manifest = work / "manifest.json"
        manifest.write_text(json.dumps({
            "language": language,
            "tts_engine": engine,
            "audio_tracks": [{"tts_text": line["text"], "tts_voice": line["voice"],
                              "speaker": line.get("speaker", "")} for line, _ in missing],
        }, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, SOUNDBOOK_TTS_ENGINE=engine, PYTHONIOENCODING="utf-8")
        if engine == "moss":
            env["MOSS_REPO"] = str(_moss_repo())
        done = subprocess.run([sys.executable, str(WORKER / "renderer" / "synthesize.py"), str(manifest)],
                              cwd=str(work), env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
        if done.returncode:
            raise RuntimeError(f"voice synthesis ({engine}) failed:\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}")
        tracks = json.loads(manifest.read_text(encoding="utf-8"))["audio_tracks"]
        for (line, cached), track in zip(missing, tracks):
            made = work / str(track.get("file") or "")
            if not track.get("file") or not made.is_file():
                raise RuntimeError(f"voice synthesis ({engine}) returned no audio for: {line['text']}")
            shutil.copyfile(made, cached)
            line["file"], line["seconds"] = cached, wav_seconds(cached)
    return engine
