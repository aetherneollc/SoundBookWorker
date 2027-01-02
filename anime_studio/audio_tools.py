"""Local audio separation (demucs), Silero VAD, SenseVoice ASR, and tempo-matched fitting."""
from __future__ import annotations

import difflib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np

from .config import REPO_ROOT
from .voice import _normalize_for_match, probe_audio_duration

SENSEVOICE_HF_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSEVOICE_HF_BASE = f"https://huggingface.co/{SENSEVOICE_HF_REPO}/resolve/main"
SENSEVOICE_SUBDIR = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"

_VAD_CACHE: tuple[Any, Any] | None = None
_ASR_CACHE: Any = None


def _get_ffmpeg(ffmpeg: str | None = None) -> str:
    if ffmpeg:
        return ffmpeg
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _load_pcm16k(wav_path: Path, ffmpeg: str | None = None) -> np.ndarray:
    ff = _get_ffmpeg(ffmpeg)
    proc = subprocess.run(
        [ff, "-nostdin", "-i", str(wav_path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg pcm decode failed on {wav_path}: {proc.stderr.decode('utf-8', 'replace')[-400:]}")
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def separate_vocals(
    wav: Path,
    out_dir: Path,
    *,
    fal_tts: Any = None,
    ffmpeg: str | None = None,
) -> tuple[Path, Path]:
    """Split audio into (vocals, accomp) WAVs using CPU demucs with caching and optional fal fallback."""
    wav = Path(wav)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    voc_dst = out_dir / f"{wav.stem}_vocals.wav"
    acc_dst = out_dir / f"{wav.stem}_accomp.wav"
    if voc_dst.is_file() and voc_dst.stat().st_size > 1000 and acc_dst.is_file() and acc_dst.stat().st_size > 1000:
        return voc_dst, acc_dst

    last_err: Exception | None = None
    for attempt in range(2):
        try:
            with tempfile.TemporaryDirectory(prefix="anime_demucs_") as td:
                cmd = [
                    sys.executable, "-m", "demucs",
                    "--two-stems", "vocals",
                    "-n", "htdemucs",
                    "-d", "cpu",
                    "-o", td,
                    str(wav),
                ]
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                    timeout=600,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"demucs failed ({proc.returncode}): {(proc.stderr or '')[-800:]}")
                stem_dir = Path(td) / "htdemucs" / wav.stem
                voc_src = stem_dir / "vocals.wav"
                acc_src = stem_dir / "no_vocals.wav"
                if not (voc_src.is_file() and acc_src.is_file()):
                    raise RuntimeError(f"demucs missing output stems under {stem_dir}")
                shutil.copy2(voc_src, voc_dst)
                shutil.copy2(acc_src, acc_dst)
                return voc_dst, acc_dst
        except Exception as exc:
            last_err = exc
            print(f"[audio_tools] demucs local attempt {attempt + 1}/2 failed on {wav.name}: {exc}", flush=True)

    if fal_tts is not None:
        print(f"[audio_tools] falling back to fal-ai/demucs for {wav.name}", flush=True)
        return fal_tts.separate_demucs(wav, voc_dst, acc_dst, ffmpeg=_get_ffmpeg(ffmpeg))

    assert last_err is not None
    raise last_err


def vad_segments(wav: Path, *, ffmpeg: str | None = None) -> list[tuple[float, float]]:
    """Return speech timestamp intervals [(start_s, end_s), ...] using cached Silero VAD."""
    global _VAD_CACHE
    import torch

    if _VAD_CACHE is None:
        model, utils = torch.hub.load("snakers4/silero-vad", "silero_vad", trust_repo=True, verbose=False)
        _VAD_CACHE = (model, utils[0])
    model, get_speech_timestamps = _VAD_CACHE
    samples = _load_pcm16k(Path(wav), ffmpeg=ffmpeg)
    if samples.size == 0:
        return []
    tensor = torch.from_numpy(samples)
    ts = get_speech_timestamps(tensor, model, sampling_rate=16000)
    return [(round(t["start"] / 16000.0, 3), round(t["end"] / 16000.0, 3)) for t in ts]


def ensure_sensevoice_models(model_dir: Path | None = None) -> tuple[Path, Path]:
    """Return local (model.int8.onnx, tokens.txt), streaming from HF if missing and auto-download is enabled."""
    base = Path(model_dir) if model_dir else (REPO_ROOT / ".models" / "sensevoice")
    if base.exists():
        models = sorted(base.rglob("model.int8.onnx")) or sorted(base.rglob("model.onnx"))
        tokens = sorted(base.rglob("tokens.txt"))
        if models and tokens:
            return models[0], tokens[0]

    auto = os.environ.get("ANIME_AUTO_DOWNLOAD_SENSEVOICE", "1").strip().lower() not in ("0", "false", "no", "off")
    if model_dir is not None or not auto:
        raise FileNotFoundError(f"SenseVoice model dir missing: {base}")

    target_dir = base / SENSEVOICE_SUBDIR
    target_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("model.int8.onnx", "tokens.txt"):
        dst = target_dir / fn
        if dst.is_file() and dst.stat().st_size > 0:
            continue
        url = f"{SENSEVOICE_HF_BASE}/{fn}"
        part = dst.with_suffix(dst.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "SoundBookWorker-anime_studio/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=300) as resp, open(part, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            if not part.is_file() or part.stat().st_size == 0:
                raise RuntimeError(f"empty download from {url}")
            part.replace(dst)
        except Exception:
            part.unlink(missing_ok=True)
            raise
    print(f"[audio_tools] downloaded SenseVoice int8 ASR model -> {target_dir}", flush=True)
    return target_dir / "model.int8.onnx", target_dir / "tokens.txt"


def _find_sensevoice_files(model_dir: Path | None = None) -> tuple[Path, Path]:
    return ensure_sensevoice_models(model_dir)


def transcribe(
    wav: Path,
    *,
    ffmpeg: str | None = None,
    model_dir: Path | None = None,
) -> dict[str, str]:
    """Transcribe WAV via local SenseVoice (sherpa-onnx), returning {'text': ..., 'lang': ...}."""
    global _ASR_CACHE
    import sherpa_onnx

    if _ASR_CACHE is None:
        model_path, tokens_path = _find_sensevoice_files(model_dir)
        _ASR_CACHE = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_path),
            tokens=str(tokens_path),
            use_itn=True,
            language="auto",
            num_threads=8,
        )
    samples = _load_pcm16k(Path(wav), ffmpeg=ffmpeg)
    if samples.size == 0:
        return {"text": "", "lang": ""}
    stream = _ASR_CACHE.create_stream()
    stream.accept_waveform(16000, samples)
    _ASR_CACHE.decode_stream(stream)
    res = stream.result
    return {
        "text": str(getattr(res, "text", "") or "").strip(),
        "lang": str(getattr(res, "lang", "") or "").strip(),
    }


def text_ratio(target: str, hyp: str) -> float:
    t_norm = _normalize_for_match(target)
    h_norm = _normalize_for_match(hyp)
    if not t_norm and not h_norm:
        return 1.0
    if not t_norm or not h_norm:
        return 0.0
    return round(difflib.SequenceMatcher(None, t_norm, h_norm).ratio(), 3)


def fit_tempo(src_dur: float, target_dur: float) -> float:
    """Compute playback tempo multiplier (src/target) clamped to [0.8, 1.25]."""
    if src_dur <= 0.0 or target_dur <= 0.0:
        return 1.0
    ratio = src_dur / target_dur
    return round(max(0.8, min(1.25, ratio)), 4)


def _atempo_chain(tempo: float) -> str:
    t = max(0.25, float(tempo))
    parts: list[str] = []
    while t > 2.0:
        parts.append("atempo=2.0")
        t /= 2.0
    while t < 0.5:
        parts.append("atempo=0.5")
        t /= 0.5
    parts.append(f"atempo={t:.4f}")
    return ",".join(parts)


def time_fit(src: Path, dst: Path, target_s: float, ffmpeg: str, *, extra_af: str = "") -> float:
    """Time-fit src audio to target_s via clamped atempo (no silence trimming); returns tempo."""
    src_p = Path(src)
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    src_dur = probe_audio_duration(src_p, ffmpeg)
    tempo = fit_tempo(src_dur, target_s)
    filters = [_atempo_chain(tempo)]
    if extra_af.strip():
        filters.append(extra_af.strip())
    filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin", "-i", str(src_p),
            "-af", ",".join(filters),
            "-ar", "48000", "-ac", "2", str(dst_p),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg time_fit failed on {src_p}: {proc.stderr.decode('utf-8', 'replace')[-600:]}")
    return tempo


SUPPORTED_ASR_LANGS = {"zh", "en", "ja", "ko", "yue"}


def _normalize_target_lang(target_lang: str) -> str:
    raw = (target_lang or "zh").strip().lower().replace("_", "-")
    base = raw.split("-", 1)[0]
    if base in ("zh", "cmn"):
        return "zh"
    if base == "jp":
        return "ja"
    if base == "kr":
        return "ko"
    return base


def decide_native(lang: str, ratio: float, speech_s: float, target_lang: str = "zh") -> str:
    """Decide whether to keep native Veo vocals, redub, or retry (no speech)."""
    if speech_s < 0.4:
        return "retry"
    norm_target = _normalize_target_lang(target_lang)
    if norm_target in SUPPORTED_ASR_LANGS and norm_target in (lang or "").lower() and ratio >= 0.75:
        return "keep"
    return "redub"
