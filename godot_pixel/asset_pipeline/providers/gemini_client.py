#!/usr/bin/env python3
"""Gemini image generation & reference-guided editing provider (``gemini-2.5-flash-image``).

Supports both credential families with ``GEMINI_API_KEY``:
- Vertex AI Express keys (``AQ....``) via
  ``https://aiplatform.googleapis.com/v1beta1/publishers/google/models/{model}:generateContent?key={key}``
- Google AI Studio keys (``AIza...``) via
  ``https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent``
  with ``x-goog-api-key`` request header.

Keys are read from ``GEMINI_API_KEY`` in the environment first, then gitignored ``.env`` /
``.dev.vars`` files, and are redacted from exceptions, logs, cache entries, and sidecars.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable, Sequence

from PIL import Image


PROVIDER = "gemini"
IMAGE_MODEL = "gemini-2.5-flash-image"
# Google image models used for sprite sheets ("Nano Banana"). Callers pass one of these
# as ``model=`` to ``gemini_t2i`` / ``gemini_edit`` / ``generate_image_bytes``.
BANANA_MODELS = (
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-image-preview",
    "gemini-3-pro-image-preview",
)
VERTEX_EXPRESS_BASE = "https://aiplatform.googleapis.com/v1beta1/publishers/google/models"
AI_STUDIO_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
USER_AGENT = "soundbook-pixel-gemini/1.0"
REQUEST_TIMEOUT = 120
MAX_ATTEMPTS = 4

PIPELINE = Path(__file__).resolve().parents[1]
REPO = PIPELINE.parents[1]
KEY_FILES = (
    REPO / ".env",
    REPO / ".dev.vars",
    REPO.parent / "SoundBookCF" / ".env",
    REPO.parent / "SoundBookCF" / ".dev.vars",
)

_ENV_LINE_RE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*\Z")
_QUERY_KEY_RE = re.compile(r"([?&]key=)[^&\s\"']+", re.IGNORECASE)
_HEADER_KEY_RE = re.compile(r"(?i)(x-goog-api-key\s*[:=]\s*)\S+")
_AQ_SHAPE_RE = re.compile(r"\bAQ\.[A-Za-z0-9._\-]{8,}\b")
_AIZA_SHAPE_RE = re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b")


class GeminiClientError(RuntimeError):
    """Raised when Gemini image generation fails; never contains raw API keys."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class GeminiKeyMissingError(GeminiClientError):
    """Raised when ``GEMINI_API_KEY`` is missing from environment and gitignored env files."""


def redact(text: object, key: str = "") -> str:
    """Scrub ``GEMINI_API_KEY`` and key-shaped tokens from ``text``."""
    value = "" if text is None else str(text)
    for secret in (key, os.environ.get("GEMINI_API_KEY", "")):
        cleaned = (secret or "").strip()
        if cleaned:
            value = value.replace(cleaned, "[redacted]")
            encoded = urllib.parse.quote(cleaned, safe="")
            if encoded != cleaned:
                value = value.replace(encoded, "[redacted]")
    value = _QUERY_KEY_RE.sub(r"\1[redacted]", value)
    value = _HEADER_KEY_RE.sub(r"\1[redacted]", value)
    value = _AQ_SHAPE_RE.sub("AQ.[redacted]", value)
    value = _AIZA_SHAPE_RE.sub("AIza[redacted]", value)
    return value


def _read_env_value(path: Path, target_name: str) -> str:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return ""
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) == target_name:
            raw = match.group(2).strip().strip("\"'")
            if raw:
                return raw
    return ""


def load_gemini_key() -> str:
    """Return ``GEMINI_API_KEY`` from environment first, then gitignored ``.env`` / ``.dev.vars``."""
    env_val = os.environ.get("GEMINI_API_KEY", "").strip().strip("\"'")
    if env_val:
        return env_val
    candidates: list[Path] = []
    extra = os.environ.get("GEMINI_KEY_FILE", "").strip()
    if extra:
        candidates.append(Path(extra))
    candidates.extend(KEY_FILES)
    for path in candidates:
        found = _read_env_value(path, "GEMINI_API_KEY")
        if found:
            return found
    raise GeminiKeyMissingError(
        "GEMINI_API_KEY is not set. Add it to the environment or a gitignored .dev.vars / .env file."
    )


def cache_dir() -> Path:
    override = (
        os.environ.get("PIXEL_GEMINI_CACHE", "").strip()
        or os.environ.get("PIXEL_PROVIDER_CACHE", "").strip()
    )
    root = Path(override) if override else PIPELINE / ".cache"
    return root / PROVIDER


def detect_endpoint_type(api_key: str) -> str:
    """Return ``'vertex_express'`` for ``AQ.`` keys, else ``'ai_studio'``."""
    return "vertex_express" if api_key.strip().startswith("AQ.") else "ai_studio"


def resolve_image_model(model: str | None = None) -> str:
    """Pick an image model: explicit argument, then ``PIXEL_BANANA_MODEL``, then the default."""
    chosen = (model or os.environ.get("PIXEL_BANANA_MODEL") or IMAGE_MODEL).strip()
    return chosen or IMAGE_MODEL


def build_endpoint(model: str = IMAGE_MODEL, api_key: str | None = None) -> tuple[str, dict[str, str], str]:
    """Build ``(url, headers, endpoint_type)`` for ``model`` and ``api_key``."""
    clean_key = (api_key if api_key is not None else load_gemini_key()).strip()
    if not clean_key:
        raise GeminiKeyMissingError("GEMINI_API_KEY is empty")
    clean_model = (model or IMAGE_MODEL).strip() or IMAGE_MODEL
    quoted_model = urllib.parse.quote(clean_model, safe="-_.")

    if clean_key.startswith("AQ."):
        quoted_key = urllib.parse.quote(clean_key, safe="")
        url = f"{VERTEX_EXPRESS_BASE}/{quoted_model}:generateContent?key={quoted_key}"
        headers = {
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        return url, headers, "vertex_express"

    url = f"{AI_STUDIO_BASE}/{quoted_model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": clean_key,
        "User-Agent": USER_AGENT,
    }
    return url, headers, "ai_studio"


ReferenceInput = Image.Image | bytes | bytearray | memoryview | str | Path


def encode_reference_image(item: ReferenceInput) -> tuple[bytes, str]:
    """Normalize a PIL image, raw image bytes, or file path into ``(png_bytes, sha256_hex)``."""
    try:
        if isinstance(item, Image.Image):
            img = item.convert("RGBA")
        elif isinstance(item, (bytes, bytearray, memoryview)):
            with Image.open(io.BytesIO(bytes(item))) as opened:
                opened.load()
                img = opened.convert("RGBA")
        elif isinstance(item, (str, Path)):
            with Image.open(Path(item)) as opened:
                opened.load()
                img = opened.convert("RGBA")
        else:
            raise TypeError(f"unsupported reference image type: {type(item).__name__}")
    except TypeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid reference image ({type(exc).__name__})") from None

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    digest = hashlib.sha256(png_bytes).hexdigest()
    return png_bytes, digest


def _normalize_modalities(modalities: Sequence[str] | None) -> list[str]:
    if not modalities:
        return ["TEXT", "IMAGE"]
    cleaned = [str(m).strip().upper() for m in modalities if str(m).strip()]
    if not cleaned or "IMAGE" not in cleaned:
        raise ValueError("response_modalities must include 'IMAGE'")
    for item in cleaned:
        if item not in {"TEXT", "IMAGE"}:
            raise ValueError(f"unsupported response modality: {item}")
    return cleaned


def build_generate_payload(
    prompt: str,
    *,
    reference_images: Iterable[ReferenceInput] | ReferenceInput | None = None,
    response_modalities: Sequence[str] = ("TEXT", "IMAGE"),
    aspect_ratio: str | None = None,
    temperature: float | None = None,
) -> tuple[dict, list[str]]:
    """Return ``(payload_dict, reference_digests)`` ready for ``:generateContent``."""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise ValueError("prompt is empty")

    refs: list[ReferenceInput] = []
    if reference_images is not None:
        if isinstance(reference_images, (Image.Image, bytes, bytearray, memoryview, str, Path)):
            refs = [reference_images]
        else:
            refs = list(reference_images)

    parts: list[dict] = []
    ref_digests: list[str] = []
    for ref in refs:
        png_bytes, digest = encode_reference_image(ref)
        ref_digests.append(digest)
        parts.append({
            "inlineData": {
                "mimeType": "image/png",
                "data": base64.b64encode(png_bytes).decode("ascii"),
            }
        })
    parts.append({"text": clean_prompt})

    gen_config: dict = {
        "responseModalities": _normalize_modalities(response_modalities),
    }
    if temperature is not None:
        gen_config["temperature"] = float(temperature)
    if aspect_ratio:
        gen_config["imageConfig"] = {"aspectRatio": str(aspect_ratio).strip()}

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_config,
    }
    return payload, ref_digests


def extract_inline_image_bytes(body: dict) -> tuple[bytes, str]:
    """Extract the first returned ``inlineData`` image from ``body`` and normalize to PNG bytes."""
    if not isinstance(body, dict):
        raise GeminiClientError("Gemini response is not a JSON object")

    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        block = body.get("promptFeedback") or body.get("error") or {}
        raise GeminiClientError(f"Gemini response returned no candidates: {json.dumps(block)[:200]}")

    notes: list[str] = []
    raw_image: bytes | None = None
    for candidate in candidates:
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            continue
        for part in parts:
            if not isinstance(part, dict):
                continue
            if isinstance(part.get("text"), str) and not part.get("thought"):
                notes.append(part["text"].strip())
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data") and raw_image is None:
                try:
                    raw_image = base64.b64decode(inline["data"])
                except Exception as exc:  # noqa: BLE001
                    raise GeminiClientError(f"Gemini inlineData base64 decode failed: {type(exc).__name__}") from None

    if not raw_image:
        finish = candidates[0].get("finishReason") if isinstance(candidates[0], dict) else None
        detail = f" (finishReason={finish})" if finish else ""
        raise GeminiClientError(f"Gemini response contained no inlineData image{detail}")

    try:
        with Image.open(io.BytesIO(raw_image)) as decoded:
            decoded.load()
            rgba = decoded.convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        raise GeminiClientError(f"Gemini returned unreadable image bytes: {type(exc).__name__}") from None

    out_buf = io.BytesIO()
    rgba.save(out_buf, format="PNG")
    return out_buf.getvalue(), "\n".join(n for n in notes if n)


def generate_image_bytes(
    prompt: str,
    *,
    reference_images: Iterable[ReferenceInput] | ReferenceInput | None = None,
    model: str = IMAGE_MODEL,
    response_modalities: Sequence[str] = ("TEXT", "IMAGE"),
    aspect_ratio: str | None = None,
    temperature: float | None = None,
    api_key: str | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    timeout: int = REQUEST_TIMEOUT,
    sleep=time.sleep,
) -> tuple[bytes, dict]:
    """Generate or edit an image with Gemini and return ``(png_bytes, metadata)``."""
    key = (api_key if api_key is not None else load_gemini_key()).strip()
    url, headers, endpoint_type = build_endpoint(model=model, api_key=key)
    payload, ref_digests = build_generate_payload(
        prompt,
        reference_images=reference_images,
        response_modalities=response_modalities,
        aspect_ratio=aspect_ratio,
        temperature=temperature,
    )
    encoded_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    last_error = "no attempt made"
    last_status: int | None = None
    attempts = max(1, int(max_attempts))

    for attempt in range(attempts):
        request = urllib.request.Request(url, data=encoded_body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw_text = response.read().decode("utf-8")
            body = json.loads(raw_text)
            png_bytes, text_note = extract_inline_image_bytes(body)
            with Image.open(io.BytesIO(png_bytes)) as check_img:
                width, height = check_img.size
            meta = {
                "provider": PROVIDER,
                "model": (model or IMAGE_MODEL).strip() or IMAGE_MODEL,
                "endpoint_type": endpoint_type,
                "size": [width, height],
                "reference_count": len(ref_digests),
                "reference_hashes": ref_digests,
                "note": redact(text_note, key)[:300] if text_note else "",
            }
            return png_bytes, meta
        except urllib.error.HTTPError as err:
            last_status = err.code
            try:
                err_body = err.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                err_body = str(err)
            detail = redact(err_body[:320], key)
            last_error = f"HTTP {err.code}: {detail}"
            if err.code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                retry_after = err.headers.get("Retry-After") if err.headers else None
                try:
                    wait_s = min(30.0, max(0.5, float(retry_after))) if retry_after else min(20.0, 1.5 * (2 ** attempt))
                except ValueError:
                    wait_s = min(20.0, 1.5 * (2 ** attempt))
                sleep(wait_s)
                continue
            raise GeminiClientError(last_error, status_code=err.code) from None
        except GeminiClientError as err:
            raise GeminiClientError(redact(err, key), status_code=err.status_code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as err:
            last_error = redact(f"{type(err).__name__}: {err}", key)
            if attempt + 1 < attempts:
                sleep(min(15.0, 1.5 * (2 ** attempt)))
                continue
            raise GeminiClientError(
                f"Gemini request failed after {attempts} attempts: {last_error}",
                status_code=last_status,
            ) from None

    raise GeminiClientError(
        f"Gemini request failed after {attempts} attempts: {last_error}",
        status_code=last_status,
    )


def request_hash(
    model: str,
    prompt: str,
    ref_digests: Sequence[str],
    modalities: Sequence[str],
    aspect_ratio: str | None,
    seed: int | None,
) -> str:
    canonical = json.dumps(
        {
            "provider": PROVIDER,
            "model": model,
            "prompt": prompt,
            "references": list(ref_digests),
            "modalities": list(modalities),
            "aspect_ratio": aspect_ratio or "",
            "seed": seed,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _save_cached_or_generate(
    prompt: str,
    *,
    reference_images: Iterable[ReferenceInput] | ReferenceInput | None,
    model: str,
    response_modalities: Sequence[str],
    aspect_ratio: str | None,
    seed: int | None,
    out: str | Path,
    tag: str,
) -> Path:
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise ValueError("prompt is empty")
    clean_model = (model or IMAGE_MODEL).strip() or IMAGE_MODEL
    modalities = _normalize_modalities(response_modalities)

    refs: list[ReferenceInput] = []
    if reference_images is not None:
        if isinstance(reference_images, (Image.Image, bytes, bytearray, memoryview, str, Path)):
            refs = [reference_images]
        else:
            refs = list(reference_images)
    encoded_refs = [encode_reference_image(ref) for ref in refs]
    ref_bytes = [item[0] for item in encoded_refs]
    ref_digests = [item[1] for item in encoded_refs]

    digest = request_hash(clean_model, clean_prompt, ref_digests, modalities, aspect_ratio, seed)
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cached_file = cache_dir() / f"{digest}.png"

    if cached_file.is_file():
        with Image.open(cached_file) as img:
            rgba = img.convert("RGBA")
            width, height = rgba.size
            rgba.save(out_path, format="PNG")
        endpoint_type = "cached"
        cached_hit = True
    else:
        png_bytes, meta = generate_image_bytes(
            clean_prompt,
            reference_images=ref_bytes if ref_bytes else None,
            model=clean_model,
            response_modalities=modalities,
            aspect_ratio=aspect_ratio,
        )
        cache_dir().mkdir(parents=True, exist_ok=True)
        partial = cached_file.with_suffix(".part")
        partial.write_bytes(png_bytes)
        os.replace(partial, cached_file)
        out_path.write_bytes(png_bytes)
        width, height = meta["size"]
        endpoint_type = meta["endpoint_type"]
        cached_hit = False

    sidecar = {
        "provider": PROVIDER,
        "model": clean_model,
        "endpoint_type": endpoint_type,
        "prompt": clean_prompt,
        "size": [width, height],
        "aspect_ratio": aspect_ratio or "",
        "reference_count": len(ref_digests),
        "reference_hashes": ref_digests,
        "seed": seed,
        "tag": tag,
        "input_hash": digest,
        "cached": cached_hit,
    }
    out_path.with_suffix(out_path.suffix + ".json").write_text(
        json.dumps(sidecar, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out_path


def gemini_t2i(
    prompt: str,
    *,
    model: str = IMAGE_MODEL,
    response_modalities: Sequence[str] = ("TEXT", "IMAGE"),
    aspect_ratio: str | None = None,
    seed: int | None = None,
    out: str | Path,
    tag: str = "",
) -> Path:
    """Generate one PNG image with ``gemini-2.5-flash-image`` and save it at ``out``."""
    return _save_cached_or_generate(
        prompt,
        reference_images=None,
        model=model,
        response_modalities=response_modalities,
        aspect_ratio=aspect_ratio,
        seed=seed,
        out=out,
        tag=tag,
    )


def gemini_edit(
    prompt: str,
    images: Iterable[ReferenceInput] | ReferenceInput,
    *,
    model: str = IMAGE_MODEL,
    response_modalities: Sequence[str] = ("TEXT", "IMAGE"),
    aspect_ratio: str | None = None,
    seed: int | None = None,
    out: str | Path,
    tag: str = "",
) -> Path:
    """Edit / guide generation with 1..8 reference images and save PNG at ``out``."""
    if isinstance(images, (Image.Image, bytes, bytearray, memoryview, str, Path)):
        ref_list = [images]
    else:
        ref_list = list(images)
    if not 1 <= len(ref_list) <= 8:
        raise ValueError("gemini_edit requires between 1 and 8 reference images")
    return _save_cached_or_generate(
        prompt,
        reference_images=ref_list,
        model=model,
        response_modalities=response_modalities,
        aspect_ratio=aspect_ratio,
        seed=seed,
        out=out,
        tag=tag,
    )


def read_sidecar(out: str | Path) -> dict:
    """Read metadata sidecar written next to ``out``."""
    path = Path(out)
    sidecar_path = path.with_suffix(path.suffix + ".json")
    try:
        return json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate or edit an image with gemini-2.5-flash-image")
    parser.add_argument("prompt")
    parser.add_argument("out", type=Path)
    parser.add_argument("--ref", action="append", default=[], help="Optional reference image path(s)")
    parser.add_argument("--aspect", default=None, help="Optional aspect ratio e.g. 1:1, 16:9, 9:16")
    parser.add_argument("--model", default=IMAGE_MODEL)
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    if args.ref:
        saved = gemini_edit(args.prompt, [Path(p) for p in args.ref], model=args.model, aspect_ratio=args.aspect, out=args.out, tag=args.tag)
    else:
        saved = gemini_t2i(args.prompt, model=args.model, aspect_ratio=args.aspect, out=args.out, tag=args.tag)
    print(json.dumps({"out": str(saved), **read_sidecar(saved)}, ensure_ascii=False))
