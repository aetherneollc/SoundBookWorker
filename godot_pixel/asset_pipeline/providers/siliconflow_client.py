#!/usr/bin/env python3
"""SiliconFlow image client (free Kolors model) with a request-hash cache.

Keys are read from ``SILICONFLOW_API_KEY`` / ``SILICONFLOW_API_KEYS`` (environment first, then
``.env`` / ``.dev.vars`` files). Keys never reach logs, exceptions, cache files or sidecars.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image


ENDPOINT = "https://api.siliconflow.cn/v1/images/generations"
FLUX_MODEL = "black-forest-labs/FLUX.1-schnell"
KOLORS_MODEL = "Kwai-Kolors/Kolors"
PROVIDER = "siliconflow"
# Kolors is listed as free on the SiliconFlow price page (checked 2026-12-02): 2 images/minute, 400/day.
KOLORS_COST_USD = 0.0
KOLORS_SIZES = {(1024, 1024), (960, 1280), (768, 1024), (720, 1440), (720, 1280)}
FLUX_SIZES = {(1024, 1024), (1024, 576), (576, 1024), (960, 1280), (768, 1024)}

PIPELINE = Path(__file__).resolve().parent.parent
REPO = PIPELINE.parent.parent
CACHE_DIR = Path(os.environ.get("PIXEL_PROVIDER_CACHE") or PIPELINE / ".cache") / PROVIDER
KEY_NAMES = ("SILICONFLOW_API_KEY", "SILICONFLOW_API_KEYS")
KEY_FILES = (
    REPO / ".env", REPO / ".dev.vars",
    REPO.parent / "SoundBookCF" / ".dev.vars", REPO.parent / "SoundBookCF" / ".env",
)
KEY_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
MAX_ATTEMPTS = 8
RATE_LIMIT_COOLDOWN = 32.0   # seconds a key rests after HTTP 429 (limit is 2 images per minute)
REQUEST_TIMEOUT = 120
USER_AGENT = "soundbook-pixel-scene/1.0"

# Monotonic time before which a key should not be used again; process-local.
_cooldown: dict[str, float] = {}
_dead: set[tuple[str, str]] = set()
_flux_disabled: bool = False


class SiliconFlowError(RuntimeError):
    """Raised when the API cannot produce an image; the message never contains a key."""


def redact(text, keys=()) -> str:
    """Remove API keys from ``text`` (known keys first, then anything that looks like one)."""
    result = str(text)
    for key in keys:
        if key:
            result = result.replace(key, "sk-***")
    return KEY_PATTERN.sub("sk-***", result)


def _split_keys(value: str) -> list[str]:
    return [part.strip().strip("\"'") for part in re.split(r"[,\s;]+", value or "") if part.strip().strip("\"'")]


def _file_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return values
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*\Z", line)
        if match and match.group(1) in KEY_NAMES:
            values[match.group(1)] = match.group(2).strip().strip("\"'")
    return values


def load_keys() -> list[str]:
    """Return every configured key, environment first, without duplicates."""
    found: list[str] = []
    for name in KEY_NAMES:
        found.extend(_split_keys(os.environ.get(name, "")))
    extra = os.environ.get("SILICONFLOW_KEY_FILE")
    for path in ([Path(extra)] if extra else []) + list(KEY_FILES):
        values = _file_values(path)
        for name in KEY_NAMES:
            found.extend(_split_keys(values.get(name, "")))
    unique: list[str] = []
    for key in found:
        if key not in unique:
            unique.append(key)
    return unique


def request_hash(payload: dict) -> str:
    """Stable hash of a request body; this is the cache key and ``source.json.input_hash``."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _pick_key(keys: list[str], model: str = "") -> tuple[str, float]:
    """Return the usable key that is ready soonest and how long to wait for it."""
    alive = [key for key in keys if (model, key) not in _dead and ("", key) not in _dead]
    if not alive:
        raise SiliconFlowError(f"every SiliconFlow key was rejected (401/403) for {model or 'api'}")
    now = time.monotonic()
    key = min(alive, key=lambda item: _cooldown.get(item, 0.0))
    return key, max(0.0, _cooldown.get(key, 0.0) - now)


def _post(payload: dict, key: str) -> dict:
    request = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            # The picture is pixelized downstream; a visible stamp would turn into noise.
            # Whoever publishes the final video is responsible for the "AI generated" label.
            "X-Enable-Watermark": os.environ.get("SILICONFLOW_WATERMARK", "0"),
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        return response.read()


def _generate(payload: dict, keys: list[str], sleep=time.sleep) -> tuple[bytes, dict]:
    """Call the API with key rotation, 429 cooldown and exponential backoff on transient errors."""
    model = str(payload.get("model", ""))
    last = "no attempt made"
    for attempt in range(MAX_ATTEMPTS):
        key, wait = _pick_key(keys, model)
        if wait > 0:
            sleep(wait)
        try:
            body = _post(payload, key)
            images = body.get("images") or body.get("data") or []
            url = images[0].get("url") if images and isinstance(images[0], dict) else None
            if not url:
                raise SiliconFlowError("response has no image url")
            # Space calls on the same key so the free 2-per-minute limit is rarely hit.
            _cooldown[key] = time.monotonic() + 2.0
            return _download(url), body
        except urllib.error.HTTPError as error:
            detail = redact(error.read().decode("utf-8", "replace")[:300], keys)
            last = f"HTTP {error.code}: {detail}"
            if error.code == 429:
                _cooldown[key] = time.monotonic() + RATE_LIMIT_COOLDOWN
            elif error.code in (401, 403):
                _dead.add((model, key))
            elif error.code in (400, 404, 413, 422):
                raise SiliconFlowError(last) from None
            else:
                _cooldown[key] = time.monotonic() + min(30.0, 2.0 ** attempt)
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as error:
            last = redact(f"{type(error).__name__}: {error}", keys)
            _cooldown[key] = time.monotonic() + min(30.0, 2.0 ** attempt)
    raise SiliconFlowError(f"SiliconFlow request failed after {MAX_ATTEMPTS} attempts: {last}")


def kolors(prompt, *, negative="", size=(1024, 1024), seed=None, steps=20, guidance=7.5, out) -> Path:
    """Generate one image with Kolors and save it as PNG at ``out``.

    Identical requests are served from the local cache. With ``seed=None`` a random seed is drawn
    and sent explicitly, so the call is still reproducible from the sidecar ``<out>.json``.
    """
    width, height = (int(part) for part in size)
    if seed is None:
        seed = random.SystemRandom().randrange(1, 2_000_000_000)
    payload = {
        "model": KOLORS_MODEL,
        "prompt": str(prompt),
        "negative_prompt": str(negative or ""),
        "image_size": f"{width}x{height}",
        "batch_size": 1,
        "seed": int(seed),
        "num_inference_steps": int(steps),
        "guidance_scale": float(guidance),
    }
    if not payload["negative_prompt"]:
        del payload["negative_prompt"]
    digest = request_hash(payload)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / f"{digest}.png"
    hit = cached.is_file()
    if not hit:
        keys = load_keys()
        if not keys:
            raise SiliconFlowError("no SiliconFlow key: set SILICONFLOW_API_KEY or SILICONFLOW_API_KEYS")
        data, _ = _generate(payload, keys)
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
        except Exception as error:  # noqa: BLE001 - any decode failure means a bad download
            raise SiliconFlowError(f"downloaded image is unreadable: {type(error).__name__}") from None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        partial = cached.with_suffix(".part")
        image.convert("RGB").save(partial, format="PNG")
        os.replace(partial, cached)
    with Image.open(cached) as image:
        image.convert("RGB").save(out, format="PNG")
    sidecar = {
        "provider": PROVIDER, "model": KOLORS_MODEL, "prompt": payload["prompt"],
        "negative": payload.get("negative_prompt", ""), "size": [width, height], "seed": payload["seed"],
        "steps": payload["num_inference_steps"], "guidance": payload["guidance_scale"],
        "input_hash": digest, "cost_usd": KOLORS_COST_USD, "cached": hit,
    }
    out.with_suffix(out.suffix + ".json").write_text(
        json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def flux_or_kolors(prompt, *, negative="", size=(1024, 1024), seed=None, out) -> Path:
    """Try FLUX.1-schnell (supports 1024x576 16:9 realistic renders), falling back to Kolors on any API error."""
    global _flux_disabled
    width, height = (int(part) for part in size)
    if (width, height) not in FLUX_SIZES:
        width, height = (1024, 576) if width > height else (1024, 1024)
    if seed is None:
        seed = random.SystemRandom().randrange(1, 2_000_000_000)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model": FLUX_MODEL,
        "prompt": str(prompt),
        "image_size": f"{width}x{height}",
        "batch_size": 1,
        "seed": int(seed),
        "num_inference_steps": 4,
    }
    digest = request_hash(payload)
    cached = CACHE_DIR / f"{digest}.png"
    hit = cached.is_file()
    try:
        if _flux_disabled and not hit:
            raise SiliconFlowError("FLUX.1-schnell disabled for current keys")
        if not hit:
            keys = load_keys()
            if not keys:
                raise SiliconFlowError("no SiliconFlow key")
            data, _ = _generate(payload, keys)
            image = Image.open(io.BytesIO(data))
            image.load()
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            partial = cached.with_suffix(".part")
            image.convert("RGB").save(partial, format="PNG")
            os.replace(partial, cached)
        with Image.open(cached) as image:
            image.convert("RGB").save(out, format="PNG")
        out.with_suffix(out.suffix + ".json").write_text(json.dumps({
            "provider": PROVIDER, "model": FLUX_MODEL, "size": [width, height],
            "seed": payload["seed"], "input_hash": digest, "cost_usd": 0.0, "cached": hit,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return out
    except Exception as exc:
        if "401/403" in str(exc):
            _flux_disabled = True
        print(f"[warn] FLUX.1-schnell unavailable ({exc}); falling back to Kolors")
        k_size = (1024, 1024) if (width, height) not in KOLORS_SIZES else (width, height)
        return kolors(prompt, negative=negative, size=k_size, seed=seed, out=out)


def read_sidecar(out) -> dict:
    """Return the metadata written next to an image by :func:`kolors` (empty when missing)."""
    path = Path(out)
    path = path.with_suffix(path.suffix + ".json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate one Kolors image")
    parser.add_argument("prompt")
    parser.add_argument("out", type=Path)
    parser.add_argument("--negative", default="")
    parser.add_argument("--size", default="1024x1024")
    parser.add_argument("--seed", type=int)
    arguments = parser.parse_args()
    dimensions = tuple(int(part) for part in arguments.size.lower().split("x"))
    result = kolors(arguments.prompt, negative=arguments.negative, size=dimensions, seed=arguments.seed,
                    out=arguments.out)
    print(json.dumps({"out": str(result), **read_sidecar(result)}, ensure_ascii=False))
