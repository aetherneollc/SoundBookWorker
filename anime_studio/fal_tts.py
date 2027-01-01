"""fal.ai TTS (IndexTTS-2 / MiniMax Speech-02 HD) and demucs fallback with strict spend cap."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

from .config import get_setting
from .voice import display_text

_FAL_SDK: Any = None


def _import_fal_sdk() -> Any:
    """Import the PyPI fal_client SDK without letting godot_pixel's local fal_client.py shadow it."""
    global _FAL_SDK
    if _FAL_SDK is not None:
        return _FAL_SDK
    cur = sys.modules.get("fal_client")
    if cur is not None and hasattr(cur, "upload_file") and hasattr(cur, "subscribe"):
        _FAL_SDK = cur
        return _FAL_SDK
    orig_mod = sys.modules.pop("fal_client", None)
    orig_path = list(sys.path)
    try:
        sys.path = [p for p in orig_path if "godot_pixel" not in str(p).replace("\\", "/")]
        import fal_client as real_fal

        if not (hasattr(real_fal, "upload_file") and hasattr(real_fal, "subscribe")):
            raise RuntimeError(f"Loaded fal_client ({getattr(real_fal, '__file__', None)}) lacks upload_file/subscribe")
        _FAL_SDK = real_fal
        return _FAL_SDK
    finally:
        sys.path = orig_path
        if orig_mod is not None:
            sys.modules["fal_client"] = orig_mod
        elif _FAL_SDK is not None:
            sys.modules["fal_client"] = _FAL_SDK

INDEXTTS_ENDPOINT = "fal-ai/index-tts-2/text-to-speech"
MINIMAX_ENDPOINT = "fal-ai/minimax/speech-02-hd"
DEMUCS_ENDPOINT = "fal-ai/demucs"

MINIMAX_VOICE_MAP = {
    "lin_xia": "female-shaonv",
    "林夏": "female-shaonv",
    "lu_chuan": "male-qn-qingse",
    "陆川": "male-qn-qingse",
}

EST_TTS_USD = 0.05
EST_DEMUCS_USD = 0.10


def _ensure_fal_key() -> None:
    if not os.environ.get("FAL_KEY"):
        val = get_setting("FAL_KEY", "")
        if val:
            os.environ["FAL_KEY"] = val
    if not os.environ.get("FAL_KEY"):
        raise RuntimeError("FAL_KEY not configured")


def map_emotion(style: str) -> str:
    low = (style or "").lower()
    if any(k in low for k in ("laugh", "teasing", "joyful", "excited")):
        return "happy"
    if any(k in low for k in ("hurt", "tearful", "sad", "regret")):
        return "sad"
    if any(k in low for k in ("awed", "wonder")):
        return "surprised"
    return "neutral"


def _extract_audio_url(result: Any, preferred_keys: tuple[str, ...] = ("audio", "audio_file", "output")) -> str | None:
    if not isinstance(result, dict):
        return None
    for k in preferred_keys:
        val = result.get(k)
        if isinstance(val, dict) and val.get("url"):
            return str(val["url"])
        if isinstance(val, str) and val.startswith("http"):
            return val
    if isinstance(result.get("url"), str) and result["url"].startswith("http"):
        return str(result["url"])
    return None


def _download_to_wav48k(url: str, dst: Path, ffmpeg: str | None = None) -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    raw = dst.with_suffix(".dl.tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "SoundBookWorker-anime_studio/1.0"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        raw.write_bytes(resp.read())
    if not ffmpeg:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg, "-y", "-nostdin", "-i", str(raw), "-ar", "48000", "-ac", "2", str(dst)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    raw.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg convert failed for {url}: {proc.stderr.decode('utf-8', 'replace')[-500:]}")
    return dst


def _mix_non_vocal_stems(stems: list[Path], dst: Path, ffmpeg: str) -> Path:
    if len(stems) == 1:
        proc = subprocess.run(
            [ffmpeg, "-y", "-nostdin", "-i", str(stems[0]), "-ar", "48000", "-ac", "2", str(dst)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=120,
        )
    else:
        inputs: list[str] = []
        for s in stems:
            inputs.extend(["-i", str(s)])
        labels = "".join(f"[{i}:a]" for i in range(len(stems)))
        fg = f"{labels}amix=inputs={len(stems)}:duration=longest:normalize=0[a]"
        proc = subprocess.run(
            [ffmpeg, "-y", "-nostdin", *inputs, "-filter_complex", fg, "-map", "[a]", "-ar", "48000", "-ac", "2", str(dst)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=120,
        )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg stem mix failed: {proc.stderr.decode('utf-8', 'replace')[-500:]}")
    return dst


class FalTTS:
    """fal.ai client wrapper with SHA1 upload cache and strict USD spend cap."""

    def __init__(
        self,
        spend_path: Path,
        *,
        uploads_path: Path | None = None,
        cap_usd: float | None = None,
        subscribe_fn: Any = None,
        upload_fn: Any = None,
    ) -> None:
        self.spend_path = Path(spend_path)
        self.uploads_path = Path(uploads_path) if uploads_path else self.spend_path.with_name("fal_uploads.json")
        if cap_usd is None:
            raw_cap = get_setting("ANIME_FAL_CAP_USD", "5.0") or "5.0"
            cap_usd = float(raw_cap)
        self.cap_usd = float(cap_usd)
        self._subscribe_fn = subscribe_fn
        self._upload_fn = upload_fn
        self.last_result_keys: list[str] = []

    def _load_ledger(self) -> dict[str, Any]:
        if self.spend_path.is_file():
            try:
                return json.loads(self.spend_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"spent_usd": 0.0, "cap_usd": self.cap_usd, "calls": []}

    def _save_ledger(self, data: dict[str, Any]) -> None:
        self.spend_path.parent.mkdir(parents=True, exist_ok=True)
        data["cap_usd"] = self.cap_usd
        self.spend_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _reserve(self, endpoint: str, est_usd: float, note: str = "") -> None:
        data = self._load_ledger()
        spent = float(data.get("spent_usd") or 0.0)
        if spent + est_usd > self.cap_usd + 1e-9:
            raise RuntimeError(
                f"fal spend cap exceeded: spent ${spent:.2f} + ${est_usd:.2f} > cap ${self.cap_usd:.2f}"
            )
        data["spent_usd"] = round(spent + est_usd, 4)
        data.setdefault("calls", []).append({"endpoint": endpoint, "est_usd": est_usd, "note": note})
        self._save_ledger(data)

    @property
    def spent_usd(self) -> float:
        return float(self._load_ledger().get("spent_usd") or 0.0)

    def _subscribe(self, endpoint: str, arguments: dict[str, Any]) -> Any:
        if self._subscribe_fn is not None:
            return self._subscribe_fn(endpoint, arguments=arguments)
        _ensure_fal_key()
        fal_client = _import_fal_sdk()

        return fal_client.subscribe(endpoint, arguments=arguments)

    def upload(self, path: Path) -> str:
        p = Path(path)
        sha1 = hashlib.sha1(p.read_bytes()).hexdigest()
        cache: dict[str, str] = {}
        if self.uploads_path.is_file():
            try:
                cache = json.loads(self.uploads_path.read_text(encoding="utf-8"))
            except Exception:
                cache = {}
        if sha1 in cache:
            return cache[sha1]
        if self._upload_fn is not None:
            url = str(self._upload_fn(str(p)))
        else:
            _ensure_fal_key()
            fal_client = _import_fal_sdk()

            url = str(fal_client.upload_file(str(p)))
        cache[sha1] = url
        self.uploads_path.parent.mkdir(parents=True, exist_ok=True)
        self.uploads_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return url

    def indextts(
        self,
        text: str,
        ref_wav: Path,
        emotion_prompt: str,
        out_path: Path,
        *,
        strength: float = 0.8,
        ffmpeg: str | None = None,
    ) -> Path:
        clean_text = display_text(text)
        self._reserve(INDEXTTS_ENDPOINT, EST_TTS_USD, note=clean_text[:24])
        args: dict[str, Any] = {
            "audio_url": self.upload(Path(ref_wav)),
            "prompt": clean_text,
            "emotion_prompt": (emotion_prompt or "").strip() or "natural, clear",
            "should_use_prompt_for_emotion": True,
            "strength": float(strength),
        }
        result = self._subscribe(INDEXTTS_ENDPOINT, args)
        self.last_result_keys = sorted(result.keys()) if isinstance(result, dict) else []
        url = _extract_audio_url(result)
        if not url:
            raise RuntimeError(f"IndexTTS-2 returned no audio URL (keys={self.last_result_keys})")
        return _download_to_wav48k(url, Path(out_path), ffmpeg=ffmpeg)

    def minimax(
        self,
        text: str,
        voice_id: str,
        emotion: str,
        out_path: Path,
        *,
        ffmpeg: str | None = None,
    ) -> Path:
        clean_text = display_text(text)
        self._reserve(MINIMAX_ENDPOINT, EST_TTS_USD, note=clean_text[:24])
        args: dict[str, Any] = {
            "text": clean_text,
            "voice_setting": {"voice_id": voice_id, "emotion": emotion, "speed": 1.0},
            "audio_setting": {"format": "mp3", "sample_rate": 32000, "channel": 1},
        }
        result = self._subscribe(MINIMAX_ENDPOINT, args)
        self.last_result_keys = sorted(result.keys()) if isinstance(result, dict) else []
        url = _extract_audio_url(result)
        if not url:
            raise RuntimeError(f"MiniMax TTS returned no audio URL (keys={self.last_result_keys})")
        return _download_to_wav48k(url, Path(out_path), ffmpeg=ffmpeg)

    def separate_demucs(
        self,
        wav: Path,
        vocals_dst: Path,
        accomp_dst: Path,
        *,
        ffmpeg: str | None = None,
    ) -> tuple[Path, Path]:
        self._reserve(DEMUCS_ENDPOINT, EST_DEMUCS_USD, note=Path(wav).name)
        result = self._subscribe(DEMUCS_ENDPOINT, {"audio_url": self.upload(Path(wav)), "model": "htdemucs"})
        self.last_result_keys = sorted(result.keys()) if isinstance(result, dict) else []
        if not ffmpeg:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        voc_url = _extract_audio_url(result, ("vocals",))
        if not voc_url:
            raise RuntimeError(f"fal demucs returned no vocals URL (keys={self.last_result_keys})")
        _download_to_wav48k(voc_url, vocals_dst, ffmpeg=ffmpeg)
        no_voc_url = _extract_audio_url(result, ("no_vocals", "accompaniment", "instrumental"))
        if no_voc_url:
            _download_to_wav48k(no_voc_url, accomp_dst, ffmpeg=ffmpeg)
            return vocals_dst, accomp_dst
        other_parts: list[Path] = []
        for idx, k in enumerate(("other", "drums", "bass")):
            u = _extract_audio_url(result, (k,))
            if u:
                tp = accomp_dst.with_name(f"{accomp_dst.stem}_{k}_{idx}.wav")
                _download_to_wav48k(u, tp, ffmpeg=ffmpeg)
                other_parts.append(tp)
        if not other_parts:
            raise RuntimeError(f"fal demucs returned no non-vocal stems (keys={self.last_result_keys})")
        _mix_non_vocal_stems(other_parts, accomp_dst, ffmpeg)
        for tp in other_parts:
            tp.unlink(missing_ok=True)
        return vocals_dst, accomp_dst
