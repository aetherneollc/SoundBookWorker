"""SiliconFlow TTS adapter (CosyVoice2-0.5B & MOSS-TTSD-v0.5) via direct API or ModelHub proxy.

Live CN pricing verified from siliconflow.cn/pricing (2027-01-01):
  - FunAudioLLM/CosyVoice2-0.5B: ¥50 / M UTF-8 bytes (~¥0.03 per 18-line episode)
  - fnlp/MOSS-TTSD-v0.5:          ¥50 / M UTF-8 bytes (~¥0.03 per 18-line episode)
"""
from __future__ import annotations

import base64
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import get_setting, redact
from .voice import display_text

SILICONFLOW_SPEECH_URL = "https://api.siliconflow.cn/v1/audio/speech"
COSYVOICE2_MODEL = "FunAudioLLM/CosyVoice2-0.5B"
MOSS_TTSD_MODEL = "fnlp/MOSS-TTSD-v0.5"
CNY_PER_UTF8_BYTE = 50.0 / 1_000_000.0  # ¥50 / M UTF-8 bytes

PRESET_VOICE_MAP = {
    "lin_xia": "diana",
    "林夏": "diana",
    "lu_chuan": "benjamin",
    "陆川": "benjamin",
    "narrator": "claire",
}


def estimate_cny(text: str) -> float:
    return round(len((text or "").encode("utf-8")) * CNY_PER_UTF8_BYTE, 6)


def _resolve_endpoint_and_key(*, prefer_modelhub: bool = False) -> tuple[str, str, str]:
    """Return (speech_url, api_key, route_name) without logging secrets."""
    sf_key = get_setting("SILICONFLOW_API_KEY", "").strip()
    mh_key = get_setting("MODELHUB_API_KEY", "").strip()
    mh_base = get_setting("MODELHUB_BASE_URL", "https://modelhub.hero-30b.workers.dev/v1").strip().rstrip("/")
    if not mh_base.endswith("/v1"):
        mh_base += "/v1"

    if sf_key and not prefer_modelhub:
        return SILICONFLOW_SPEECH_URL, sf_key, "siliconflow_direct"
    if mh_key:
        return f"{mh_base}/audio/speech", mh_key, "modelhub_proxy"
    if sf_key:
        return SILICONFLOW_SPEECH_URL, sf_key, "siliconflow_direct"
    raise RuntimeError("Neither SILICONFLOW_API_KEY nor MODELHUB_API_KEY is configured")


def _convert_to_wav48k(raw_bytes: bytes, dst: Path, ffmpeg: str | None = None) -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".sf.tmp")
    tmp.write_bytes(raw_bytes)
    try:
        if not ffmpeg:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [ffmpeg, "-y", "-nostdin", "-i", str(tmp), "-ar", "48000", "-ac", "2", "-sample_fmt", "s16", str(dst)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=120,
        )
        if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size <= 1000:
            raise RuntimeError(f"ffmpeg convert failed: {proc.stderr.decode('utf-8', 'replace')[-400:]}")
        return dst
    finally:
        tmp.unlink(missing_ok=True)


def _record_spend(spend_path: Path | None, *, model: str, text: str, route: str) -> None:
    if spend_path is None:
        return
    p = Path(spend_path)
    data: dict[str, Any] = {"spent_cny": 0.0, "total_bytes": 0, "calls": []}
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    n_bytes = len((text or "").encode("utf-8"))
    cost = round(n_bytes * CNY_PER_UTF8_BYTE, 6)
    data["total_bytes"] = int(data.get("total_bytes") or 0) + n_bytes
    data["spent_cny"] = round(float(data.get("spent_cny") or 0.0) + cost, 6)
    data.setdefault("calls", []).append({
        "model": model,
        "route": route,
        "bytes": n_bytes,
        "est_cny": cost,
        "note": text[:24],
    })
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _encode_ref_data_uri(ref_wav: Path, ffmpeg: str | None = None) -> str:
    """Encode reference WAV as compact mono 24 kHz base64 data URI for dynamic cloning."""
    if not ffmpeg:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-i", str(ref_wav), "-ar", "24000", "-ac", "1", "-f", "wav", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0 or len(proc.stdout) <= 1000:
        b64 = base64.b64encode(Path(ref_wav).read_bytes()).decode("ascii")
    else:
        b64 = base64.b64encode(proc.stdout).decode("ascii")
    return f"data:audio/wav;base64,{b64}"


def synthesize_siliconflow(
    text: str,
    *,
    model: str = COSYVOICE2_MODEL,
    speaker: str = "lin_xia",
    voice_name: str | None = None,
    ref_wav: Path | None = None,
    ref_text: str = "",
    speed: float = 1.0,
    out_path: Path,
    spend_path: Path | None = None,
    prefer_modelhub: bool = False,
    ffmpeg: str | None = None,
    max_retries: int = 2,
    urlopen_fn: Any = None,
) -> Path:
    """Synthesize speech via SiliconFlow `/audio/speech` (supports preset voices & dynamic cloning)."""
    clean_text = display_text(text)
    url, key, route = _resolve_endpoint_and_key(prefer_modelhub=prefer_modelhub)
    wire_model = f"siliconflow/{model}" if (route == "modelhub_proxy" and not model.startswith("siliconflow/")) else model
    preset = (voice_name or PRESET_VOICE_MAP.get(speaker) or "diana").strip()
    if ":" in preset:
        voice_spec = preset
    else:
        voice_spec = f"{model}:{preset}"

    payload: dict[str, Any] = {
        "model": wire_model,
        "input": clean_text,
        "response_format": "wav",
        "speed": max(0.25, min(4.0, float(speed))),
        "gain": 0.0,
    }
    if ref_wav is not None and Path(ref_wav).is_file() and model == COSYVOICE2_MODEL:
        payload["voice"] = ""
        payload["references"] = [{
            "audio": _encode_ref_data_uri(Path(ref_wav), ffmpeg=ffmpeg),
            "text": (ref_text or "").strip(),
        }]
    else:
        payload["voice"] = voice_spec

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "SoundBookWorker-anime_studio/1.0",
        },
    )
    opener = urlopen_fn or urllib.request.urlopen
    last_err: Exception | None = None
    for attempt in range(max(1, max_retries + 1)):
        try:
            with opener(req, timeout=90) as resp:
                raw = resp.read()
            if not raw or len(raw) <= 512:
                raise RuntimeError(f"SiliconFlow TTS returned empty audio ({len(raw)} bytes)")
            dst = _convert_to_wav48k(raw, Path(out_path), ffmpeg=ffmpeg)
            _record_spend(spend_path, model=model, text=clean_text, route=route)
            return dst
        except urllib.error.HTTPError as exc:
            err_body = redact(exc.read().decode("utf-8", "replace")[:300])
            last_err = RuntimeError(f"SiliconFlow TTS HTTP {exc.code} ({wire_model}): {err_body}")
            if exc.code == 429 and attempt < max_retries:
                time.sleep(20.0 * (attempt + 1))
                continue
            raise last_err from exc
        except Exception as exc:
            last_err = RuntimeError(f"SiliconFlow TTS failed ({wire_model}): {redact(str(exc)[:240])}")
            if attempt < max_retries:
                time.sleep(3.0 * (attempt + 1))
                continue
            raise last_err from exc
    assert last_err is not None
    raise last_err
