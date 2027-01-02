"""Minimal stdlib dual-backend REST client for Gemini (Vertex AI Express + AI Studio Interactions).

Backend selection:
  - Keys starting with ``AQ.`` route directly to Vertex AI Express
    (``aiplatform.googleapis.com/v1beta1/publishers/google/models/{model}:generateContent``).
  - Other keys try AI Studio Interactions API first and automatically fall back to
    Vertex AI Express on HTTP 403 ``API_KEY_SERVICE_BLOCKED``.

Covers: structured JSON generation, multimodal image/video QC, TTS (with raw PCM->WAV
wrapping), and Lyria music generation (``generateContent`` or ``:predict``).
"""
from __future__ import annotations

import base64
import io
import json
import mimetypes
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_DIRECTOR_FALLBACK,
    DEFAULT_QC_FALLBACK,
    MUSIC_FALLBACK_MODELS,
    director_model,
    get_setting,
    load_gemini_key,
    modelhub_text_models,
    music_model,
    qc_model,
    redact,
    tts_model,
)

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
VERTEX_EXPRESS_BASE = "https://aiplatform.googleapis.com/v1beta1/publishers/google/models"
INLINE_VIDEO_MAX_BYTES = 18 * 1024 * 1024
DEFAULT_TTS_FALLBACK_MODELS = ("gemini-2.5-pro-preview-tts",)
MODELHUB_VISION_MODEL = "auto/vision"


class MusicUnavailable(RuntimeError):
    """Raised when AI music generation is unavailable for the active API key/backend."""


def is_vertex_express_key(api_key: str) -> bool:
    return (api_key or "").strip().startswith("AQ.")


def parse_pcm_sample_rate(mime_type: str, default: int = 24000) -> int:
    m = re.search(r"rate=(\d+)", mime_type or "", flags=re.IGNORECASE)
    if m:
        try:
            rate = int(m.group(1))
            if 8000 <= rate <= 96000:
                return rate
        except ValueError:
            pass
    return default


def ensure_wav_bytes(audio_bytes: bytes, mime_type: str) -> bytes:
    """Wrap raw linear PCM audio (e.g. ``audio/L16;codec=pcm;rate=24000``) in a WAV container."""
    if not audio_bytes:
        return audio_bytes
    if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        return audio_bytes
    low = (mime_type or "").lower()
    if "pcm" in low or "l16" in low:
        rate = parse_pcm_sample_rate(mime_type, default=24000)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(audio_bytes)
        return buf.getvalue()
    return audio_bytes


def _extract_steps_text(payload: dict[str, Any]) -> str:
    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"]
    chunks: list[str] = []
    for step in payload.get("steps") or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for item in step.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = item.get("text")
                if isinstance(txt, str):
                    chunks.append(txt)
    if chunks:
        return "\n".join(chunks).strip()
    for c in payload.get("outputs") or []:
        if isinstance(c, dict) and isinstance(c.get("text"), str):
            chunks.append(c["text"])
    return "\n".join(chunks).strip()


def _extract_steps_audio(payload: dict[str, Any]) -> tuple[bytes, str] | None:
    out_audio = payload.get("output_audio")
    if isinstance(out_audio, dict) and out_audio.get("data"):
        return base64.b64decode(out_audio["data"]), str(out_audio.get("mime_type") or "audio/wav")
    last: tuple[bytes, str] | None = None
    for step in payload.get("steps") or []:
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for item in step.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "audio" and item.get("data"):
                last = (
                    base64.b64decode(item["data"]),
                    str(item.get("mime_type") or "audio/wav"),
                )
    return last


def _extract_vertex_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for cand in payload.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is True:
                continue
            txt = part.get("text")
            if isinstance(txt, str):
                chunks.append(txt)
        if chunks:
            break
    return "\n".join(chunks).strip()


def _extract_vertex_audio(payload: dict[str, Any]) -> tuple[bytes, str] | None:
    for cand in payload.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/L16;codec=pcm;rate=24000")
                return base64.b64decode(inline["data"]), mime
    for pred in payload.get("predictions") or []:
        if not isinstance(pred, dict):
            continue
        b64 = pred.get("audioContent") or pred.get("bytesBase64Encoded")
        if b64:
            mime = str(pred.get("mimeType") or "audio/wav")
            return base64.b64decode(b64), mime
    return None


def _to_vertex_parts(user_parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in user_parts:
        kind = item.get("type")
        if kind == "text":
            out.append({"text": str(item.get("text") or "")})
        elif kind in ("image", "video", "audio") and item.get("data"):
            default_mt = "image/png" if kind == "image" else ("video/mp4" if kind == "video" else "audio/wav")
            out.append(
                {
                    "inlineData": {
                        "mimeType": str(item.get("mime_type") or default_mt),
                        "data": item["data"],
                    }
                }
            )
    return out


def _parse_json_text(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    candidate = s[start : end + 1] if (start != -1 and end != -1 and end > start) else s
    try:
        return json.loads(candidate, strict=False)
    except json.JSONDecodeError:
        # Repair common LLM slip: trailing commas before } or ]
        repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
        return json.loads(repaired, strict=False)


def _guess_mime(path: Path, default: str = "image/png") -> str:
    mt, _ = mimetypes.guess_type(str(path))
    return mt or default


def _encode_image_for_llm(path: Path, *, max_dim: int = 1024, quality: int = 85) -> tuple[str, str]:
    """Downscale an image in memory and encode as JPEG so bytes match MIME type and stay compact."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                rgba = img.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                rgb = bg
            else:
                rgb = img.convert("RGB")
            if max(rgb.size) > max_dim:
                rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii"), "image/jpeg"
    except Exception:
        return base64.b64encode(path.read_bytes()).decode("ascii"), _guess_mime(path, "image/png")


def extract_video_frames(video_path: Path, ffmpeg: str, count: int = 6) -> list[Path]:
    """Extract evenly spaced JPEG frames from a video clip for fallback QC."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="anime_qc_frames_"))
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr or "")
    dur = (int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])) if m else 5.0
    dur = max(0.5, dur)
    frames: list[Path] = []
    for idx in range(count):
        ts = min(max(0.05, dur * (idx + 0.5) / count), max(0.05, dur - 0.05))
        dst = tmp_dir / f"frame_{idx:02d}.jpg"
        proc = subprocess.run(
            [
                ffmpeg, "-y", "-nostdin", "-ss", f"{ts:.3f}", "-i", str(video_path),
                "-frames:v", "1", "-q:v", "3", str(dst),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
            frames.append(dst)
    return frames


class GeminiClient:
    """Thin stdlib wrapper supporting both Vertex AI Express and AI Studio Interactions."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        timeout_s: float = 180.0,
        max_retries: int = 3,
    ) -> None:
        self._api_key = api_key
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._force_vertex = False
        self._speech_meta_key = "speech_metadata"
        self.last_backend: str = ""
        self.last_tts_model: str = ""

    @property
    def api_key(self) -> str:
        if not self._api_key:
            self._api_key = load_gemini_key()
        return self._api_key

    def use_vertex(self) -> bool:
        return self._force_vertex or is_vertex_express_key(self.api_key)

    def _http_post_json(self, url: str, body: dict[str, Any], headers: dict[str, str], label: str) -> dict[str, Any]:
        key = self.api_key
        raw_body = json.dumps(body).encode("utf-8")
        attempt = 0
        while True:
            req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
                return json.loads(text)
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:800]
                safe = redact(err_body, (key,))
                # Vertex Express intermittently returns 403 "eligible paid billing account" on load-balanced nodes.
                if exc.code == 403 and "eligible paid billing account" in err_body.lower() and attempt < 1:
                    time.sleep(3.0)
                    attempt += 1
                    continue
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    delay = min(30.0, 2.0 ** (attempt + 1))
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise RuntimeError(f"Gemini API HTTP {exc.code} ({label}): {safe}") from exc
            except urllib.error.URLError as exc:
                if attempt < self.max_retries:
                    time.sleep(2.0 ** (attempt + 1))
                    attempt += 1
                    continue
                raise RuntimeError(f"Gemini API network error ({label}): {redact(str(exc), (key,))}") from exc

    def _post_interaction(self, body: dict[str, Any]) -> dict[str, Any]:
        key = self.api_key
        headers = {
            "x-goog-api-key": key,
            "Content-Type": "application/json",
            "Api-Revision": API_REVISION,
        }
        return self._http_post_json(INTERACTIONS_URL, body, headers, f"interactions:{body.get('model')}")

    def _post_vertex(self, model: str, body: dict[str, Any], *, method: str = "generateContent") -> dict[str, Any]:
        key = urllib.parse.quote(self.api_key, safe="")
        url = f"{VERTEX_EXPRESS_BASE}/{model}:{method}?key={key}"
        return self._http_post_json(url, body, {"Content-Type": "application/json"}, f"vertex:{model}:{method}")

    def _vertex_generate_json(
        self,
        *,
        model: str,
        system: str,
        user_parts: list[dict[str, Any]],
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        vparts = _to_vertex_parts(user_parts)
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": vparts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        try:
            payload = self._post_vertex(model, body)
        except RuntimeError as exc:
            if "HTTP 400" not in str(exc):
                raise
            # Retry once without strict responseSchema (schema constraints embedded in system prompt).
            fallback_sys = f"{system}\n\nReturn strictly valid JSON matching this schema:\n{json.dumps(schema)}"
            body_plain: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": fallback_sys}]},
                "contents": [{"role": "user", "parts": vparts}],
                "generationConfig": {"responseMimeType": "application/json"},
            }
            payload = self._post_vertex(model, body_plain)
        txt = _extract_vertex_text(payload)
        self.last_backend = f"vertex:{model}"
        return _parse_json_text(txt)

    def _modelhub_post(self, mh_base: str, mh_key: str, body: dict[str, Any], *, timeout_s: float = 120.0) -> str:
        req = urllib.request.Request(
            f"{mh_base}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {mh_key}",
                "Content-Type": "application/json",
                "User-Agent": "SoundBookWorker/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = redact(exc.read().decode("utf-8", errors="replace")[:2000], (mh_key,))
            raise RuntimeError(f"ModelHub HTTP {exc.code}: {detail}") from exc
        return str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "")

    def _modelhub_generate_json(
        self,
        *,
        system: str,
        user_parts: list[dict[str, Any]],
        schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        mh_base = get_setting("MODELHUB_BASE_URL", "").strip().rstrip("/")
        mh_key = get_setting("MODELHUB_API_KEY", "").strip()
        if not mh_base or not mh_key:
            raise RuntimeError("MODELHUB_BASE_URL/MODELHUB_API_KEY not configured for fallback")

        has_media = any(item.get("type") in ("image", "video") and item.get("data") for item in user_parts)
        text_models = list(modelhub_text_models())
        if model:
            candidates = [model]
        elif has_media:
            candidates = [MODELHUB_VISION_MODEL]
        else:
            candidates = [*text_models, MODELHUB_VISION_MODEL]

        content: list[dict[str, Any]] = []
        for item in user_parts:
            kind = item.get("type")
            if kind == "text":
                content.append({"type": "text", "text": str(item.get("text") or "")})
            elif kind == "image" and item.get("data"):
                mt = str(item.get("mime_type") or "image/png")
                content.append({"type": "image_url", "image_url": {"url": f"data:{mt};base64,{item['data']}"}})
            elif kind == "video" and item.get("data"):
                continue
        content.append(
            {
                "type": "text",
                "text": (
                    "Return strictly valid JSON only (no markdown prose, never use unescaped double quotes inside string values, "
                    "keep each prompt under 45 words) "
                    f"matching this schema:\n{json.dumps(schema)}"
                ),
            }
        )

        repair_model = text_models[0] if text_models else MODELHUB_VISION_MODEL
        repairs_used = 0
        last_exc: Exception | None = None

        req_timeout_s = 150.0 if has_media else 120.0
        for cand_model in candidates:
            body: dict[str, Any] = {
                "model": cand_model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
                "max_tokens": 8192,
            }
            if not has_media:
                body["response_format"] = {"type": "json_object"}
            try:
                txt = self._modelhub_post(mh_base, mh_key, body, timeout_s=req_timeout_s)
            except RuntimeError as exc:
                if "HTTP 400" in str(exc) and "response_format" in body:
                    body.pop("response_format", None)
                    try:
                        txt = self._modelhub_post(mh_base, mh_key, body, timeout_s=req_timeout_s)
                    except Exception as exc2:
                        last_exc = exc2
                        continue
                else:
                    last_exc = exc
                    continue
            except Exception as exc:
                last_exc = exc
                continue

            try:
                parsed = _parse_json_text(txt)
                self.last_backend = f"modelhub:{cand_model}"
                return parsed
            except Exception as parse_exc:
                last_exc = parse_exc
                if repairs_used < 2:
                    repairs_used += 1
                    repair_prompt = (
                        "Fix the following into strictly valid JSON matching this schema. Output only JSON:\n"
                        f"{json.dumps(schema)}\n\nBroken output:\n{txt[:12000]}"
                    )
                    repair_body: dict[str, Any] = {
                        "model": repair_model,
                        "messages": [{"role": "user", "content": repair_prompt}],
                        "max_tokens": 8192,
                        "response_format": {"type": "json_object"},
                    }
                    try:
                        repaired_txt = self._modelhub_post(mh_base, mh_key, repair_body)
                        parsed = _parse_json_text(repaired_txt)
                        self.last_backend = f"modelhub:{repair_model}(repaired)"
                        return parsed
                    except Exception as rep_exc:
                        last_exc = rep_exc
                        continue
        assert last_exc is not None
        raise last_exc

    def generate_json(
        self,
        *,
        system: str,
        user_parts: list[dict[str, Any]],
        schema: dict[str, Any],
        model: str | None = None,
        fallback_model: str | None = None,
        allow_modelhub_fallback: bool = True,
    ) -> dict[str, Any]:
        primary = model or director_model()
        candidates = [primary]
        fb = fallback_model or DEFAULT_DIRECTOR_FALLBACK
        if fb and fb != primary:
            candidates.append(fb)
        last_err: Exception | None = None
        for m in candidates:
            if self.use_vertex():
                try:
                    return self._vertex_generate_json(model=m, system=system, user_parts=user_parts, schema=schema)
                except Exception as exc:
                    last_err = exc
                    continue

            body: dict[str, Any] = {
                "model": m,
                "system_instruction": system,
                "input": user_parts,
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
            }
            try:
                payload = self._post_interaction(body)
                txt = _extract_steps_text(payload)
                self.last_backend = f"interactions:{m}"
                return _parse_json_text(txt)
            except Exception as exc:
                if "API_KEY_SERVICE_BLOCKED" in str(exc):
                    self._force_vertex = True
                    try:
                        return self._vertex_generate_json(model=m, system=system, user_parts=user_parts, schema=schema)
                    except Exception as vexc:
                        last_err = vexc
                        continue
                last_err = exc
                continue
        # Final fallback: ModelHub auto/vision (configured in env / .env).
        if allow_modelhub_fallback:
            try:
                return self._modelhub_generate_json(system=system, user_parts=user_parts, schema=schema)
            except Exception as mh_exc:
                assert last_err is not None
                raise RuntimeError(f"{last_err}; modelhub fallback failed: {mh_exc}") from mh_exc
        assert last_err is not None
        raise last_err

    def score_images(
        self,
        *,
        system: str,
        prompt: str,
        images: list[tuple[str, Path]],
        schema: dict[str, Any],
        model: str | None = None,
    ) -> dict[str, Any]:
        parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for label, path in images:
            p = Path(path)
            if not p.is_file():
                continue
            parts.append({"type": "text", "text": f"[Image: {label}]"})
            img_b64, img_mime = _encode_image_for_llm(p)
            parts.append(
                {
                    "type": "image",
                    "data": img_b64,
                    "mime_type": img_mime,
                }
            )
        return self.generate_json(
            system=system,
            user_parts=parts,
            schema=schema,
            model=model or qc_model(),
            fallback_model=DEFAULT_QC_FALLBACK,
        )

    def score_video(
        self,
        *,
        system: str,
        prompt: str,
        video_path: Path,
        keyframe_path: Path | None,
        schema: dict[str, Any],
        ffmpeg: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        vp = Path(video_path)
        parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if keyframe_path and Path(keyframe_path).is_file():
            kp = Path(keyframe_path)
            parts.append({"type": "text", "text": "[Start Keyframe Reference]"})
            kf_b64, kf_mime = _encode_image_for_llm(kp)
            parts.append(
                {
                    "type": "image",
                    "data": kf_b64,
                    "mime_type": kf_mime,
                }
            )
        size = vp.stat().st_size if vp.is_file() else 0
        if 0 < size <= INLINE_VIDEO_MAX_BYTES:
            parts.append({"type": "text", "text": "[Candidate Video Clip]"})
            parts.append(
                {
                    "type": "video",
                    "data": base64.b64encode(vp.read_bytes()).decode("ascii"),
                    "mime_type": "video/mp4",
                }
            )
        else:
            if not ffmpeg:
                from renderer.mux import ffmpeg_executable

                ffmpeg = ffmpeg_executable()
            frames = extract_video_frames(vp, ffmpeg, count=3)
            for idx, fp in enumerate(frames):
                parts.append({"type": "text", "text": f"[Video Frame {idx + 1}/{len(frames)}]"})
                fr_b64, fr_mime = _encode_image_for_llm(fp)
                parts.append(
                    {
                        "type": "image",
                        "data": fr_b64,
                        "mime_type": fr_mime,
                    }
                )
        has_inline_video = any(p.get("type") == "video" for p in parts)
        try:
            return self.generate_json(
                system=system,
                user_parts=parts,
                schema=schema,
                model=model or qc_model(),
                fallback_model=DEFAULT_QC_FALLBACK,
                allow_modelhub_fallback=not has_inline_video,
            )
        except Exception:
            if has_inline_video:
                if not ffmpeg:
                    from renderer.mux import ffmpeg_executable

                    ffmpeg = ffmpeg_executable()
                frame_parts = [p for p in parts if p.get("type") != "video" and p.get("text") != "[Candidate Video Clip]"]
                for idx, fp in enumerate(extract_video_frames(vp, ffmpeg, count=3)):
                    frame_parts.append({"type": "text", "text": f"[Video Frame {idx + 1}/3]"})
                    fr_b64, fr_mime = _encode_image_for_llm(fp)
                    frame_parts.append(
                        {
                            "type": "image",
                            "data": fr_b64,
                            "mime_type": fr_mime,
                        }
                    )
                return self._modelhub_generate_json(system=system, user_parts=frame_parts, schema=schema)
            raise

    def _vertex_tts(self, text: str, *, voice: str, style: str, model: str) -> tuple[bytes, str]:
        style_clean = " ".join((style or "").strip().split()[:20]).strip()
        part: dict[str, Any] = {"text": text}
        if style_clean:
            part[self._speech_meta_key] = {"style": style_clean}
        body = {
            "contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice},
                    }
                },
            },
        }
        try:
            payload = self._post_vertex(model, body)
        except Exception as exc:
            err_msg = str(exc)
            if (
                style_clean
                and self._speech_meta_key == "speech_metadata"
                and (
                    "speech_metadata" in err_msg
                    or "Unknown name" in err_msg
                    or "HTTP 400" in err_msg
                )
            ):
                self._speech_meta_key = "speechMetadata"
                part_retry: dict[str, Any] = {"text": text, "speechMetadata": {"style": style_clean}}
                body_retry = {
                    "contents": [{"role": "user", "parts": [part_retry]}],
                    "generationConfig": body["generationConfig"],
                }
                payload = self._post_vertex(model, body_retry)
            else:
                raise
        audio = _extract_vertex_audio(payload)
        if not audio:
            raise RuntimeError(f"Vertex TTS ({model}) returned no audio data")
        return audio

    def transcribe(self, audio_path: Path) -> str:
        """Transcribe a short WAV file using Vertex Gemini JSON output."""
        p = Path(audio_path)
        schema = {
            "type": "object",
            "properties": {"transcript": {"type": "string"}},
            "required": ["transcript"],
        }
        parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": "Transcribe the spoken speech verbatim in its original language. Return every repeated word or phrase exactly as spoken.",
            },
            {
                "type": "audio",
                "data": base64.b64encode(p.read_bytes()).decode("ascii"),
                "mime_type": "audio/wav",
            },
        ]
        res = self.generate_json(
            system="You are a strict verbatim speech transcriber. Output only JSON.",
            user_parts=parts,
            schema=schema,
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-4-hydrogen",
            allow_modelhub_fallback=False,
        )
        return str(res.get("transcript") or "").strip()

    def tts_pro_acting(
        self,
        text: str,
        *,
        voice: str = "Kore",
        style: str = "",
        language: str = "zh",
        out_path: Path,
    ) -> Path:
        """Synthesize via gemini-2.5-pro-preview-tts using a localized acting directive prefix (no speech_metadata)."""
        model = "gemini-2.5-pro-preview-tts"
        lang_base = (language or "zh").strip().lower().replace("_", "-").split("-", 1)[0]
        style_clean = " ".join((style or "").strip().split()[:20]).strip()
        if lang_base in ("zh", "cmn", "yue"):
            tone = style_clean or "自然温暖"
            directed = f"请用{tone}的语气自然表演以下台词，像剧场版动画声优一样有呼吸感和情绪起伏，只念台词内容：\n{text}"
        elif lang_base in ("ja", "jp"):
            tone = style_clean or "自然で感情豊かな"
            directed = f"次のアニメの台詞を、{tone}感情と劇場版アニメ声優のような自然な息遣いで演じてください。台詞のみを読み上げてください：\n{text}"
        elif lang_base in ("ko", "kr"):
            tone = style_clean or "자연스럽고 감정적인"
            directed = f"다음 애니메이션 대사를 {tone} 감정과 극장판 성우 같은 자연스러운 호흡으로 연기해 주세요. 대사 내용만 읽으세요:\n{text}"
        else:
            tone = style_clean or "natural, expressive"
            directed = (
                f"Perform the following anime dialogue line naturally with {tone} emotion "
                f"and cinematic voice-acting nuance. Speak only the line itself:\n{text}"
            )
        dst = Path(out_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not self.use_vertex():
            body = {
                "model": model,
                "input": [{"type": "user_input", "content": [{"type": "text", "text": directed}]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": voice}]},
            }
            try:
                payload = self._post_interaction(body)
                audio = _extract_steps_audio(payload)
                if not audio:
                    raise RuntimeError(f"Gemini TTS ({model}) returned no audio data")
                raw_bytes, mime = audio
                dst.write_bytes(ensure_wav_bytes(raw_bytes, mime))
                self.last_tts_model = model
                return dst
            except Exception as exc:
                if "API_KEY_SERVICE_BLOCKED" not in str(exc):
                    raise
                self._force_vertex = True
        raw_bytes, mime = self._vertex_tts(directed, voice=voice, style="", model=model)
        dst.write_bytes(ensure_wav_bytes(raw_bytes, mime))
        self.last_tts_model = model
        return dst

    def tts(
        self,
        text: str,
        *,
        voice: str = "Kore",
        style: str = "",
        out_path: Path,
        model: str | None = None,
    ) -> Path:
        primary = model or tts_model()
        candidates = [primary, *[m for m in DEFAULT_TTS_FALLBACK_MODELS if m != primary]]
        dst = Path(out_path)
        dst.parent.mkdir(parents=True, exist_ok=True)

        if not self.use_vertex():
            content_item: dict[str, Any] = {"type": "text", "text": text}
            if style.strip():
                content_item["annotations"] = [{"type": "speech_metadata", "style": style.strip()}]
            body = {
                "model": primary,
                "input": [{"type": "user_input", "content": [content_item]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": voice}]},
            }
            try:
                payload = self._post_interaction(body)
                audio = _extract_steps_audio(payload)
                if not audio:
                    raise RuntimeError(f"Gemini TTS returned no audio data (model={primary})")
                raw_bytes, mime = audio
                dst.write_bytes(ensure_wav_bytes(raw_bytes, mime))
                self.last_tts_model = primary
                return dst
            except Exception as exc:
                if "API_KEY_SERVICE_BLOCKED" not in str(exc):
                    raise
                self._force_vertex = True

        last_err: Exception | None = None
        for m in candidates:
            try:
                raw_bytes, mime = self._vertex_tts(text, voice=voice, style=style, model=m)
                dst.write_bytes(ensure_wav_bytes(raw_bytes, mime))
                self.last_tts_model = m
                return dst
            except Exception as exc:
                last_err = exc
                continue
        assert last_err is not None
        raise last_err

    def music(
        self,
        prompt: str,
        *,
        seconds: float = 30.0,
        out_path: Path,
        model: str | None = None,
    ) -> Path:
        dur_hint = max(10, int(round(seconds)))
        full_prompt = (
            f"{prompt.strip()}. Target duration approximately {dur_hint} seconds. "
            "Instrumental only, no vocals, no lyrics, studio-quality cinematic film score."
        )
        dst = Path(out_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if self.use_vertex():
            body = {
                "instances": [
                    {
                        "prompt": full_prompt,
                        "negative_prompt": "vocals, singing, speech, lyrics, talking",
                    }
                ],
                "parameters": {"sample_count": 1},
            }
            try:
                payload = self._post_vertex("lyria-002", body, method="predict")
            except RuntimeError as exc:
                msg = str(exc)
                if any(tok in msg for tok in ("HTTP 403", "HTTP 404", "API_KEY_SERVICE_BLOCKED")):
                    raise MusicUnavailable(f"Vertex Lyria unavailable: {msg}") from exc
                raise
            audio = _extract_vertex_audio(payload)
            if not audio:
                raise RuntimeError("Vertex lyria-002 returned no audio")
            raw_bytes, mime = audio
            data = ensure_wav_bytes(raw_bytes, mime)
            if ("wav" in mime.lower() or "pcm" in mime.lower() or "l16" in mime.lower()) and dst.suffix.lower() != ".wav":
                dst = dst.with_suffix(".wav")
            dst.write_bytes(data)
            self.last_backend = "vertex:lyria-002"
            return dst
        primary = model or music_model()
        candidates = [primary, *[m for m in MUSIC_FALLBACK_MODELS if m != primary]]
        last_err: Exception | None = None

        for m in candidates:
            try:
                body = {"model": m, "input": full_prompt}
                payload = self._post_interaction(body)
                audio = _extract_steps_audio(payload)
                if not audio:
                    raise RuntimeError(f"Lyria model {m} returned no audio")
                raw_bytes, mime = audio
                data = ensure_wav_bytes(raw_bytes, mime)
                if ("wav" in mime or "pcm" in mime or "l16" in mime) and dst.suffix.lower() != ".wav":
                    dst = dst.with_suffix(".wav")
                dst.write_bytes(data)
                return dst
            except Exception as exc:
                if "API_KEY_SERVICE_BLOCKED" in str(exc):
                    self._force_vertex = True
                    raise MusicUnavailable("Lyria unavailable on Vertex Express key; skipping AI score") from exc
                last_err = exc
                continue
        assert last_err is not None
        raise last_err
