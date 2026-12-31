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


DEFAULT_BASE_URL = "https://modelhub.hero-30b.workers.dev/v1"
ENDPOINT = f"{DEFAULT_BASE_URL}/images/generations"
FREE_IMAGE_MODEL = "auto/image-free"
FLUX_MODEL = FREE_IMAGE_MODEL
KOLORS_MODEL = FREE_IMAGE_MODEL
PROVIDER = "modelhub"
KOLORS_COST_USD = 0.0
KOLORS_SIZES = {(1024, 1024), (960, 1280), (768, 1024), (720, 1440), (720, 1280)}
FLUX_SIZES = {(1024, 1024), (1024, 576), (576, 1024), (960, 1280), (768, 1024)}

PIPELINE = Path(__file__).resolve().parent.parent
REPO = PIPELINE.parent.parent
CACHE_DIR = Path(os.environ.get("PIXEL_PROVIDER_CACHE") or PIPELINE / ".cache") / PROVIDER
KEY_NAMES = ("MODELHUB_API_KEY",)
KEY_FILES = (
    REPO / ".env",
    REPO / ".dev.vars",
    REPO.parent / "SoundBookCF" / ".dev.vars",
    REPO.parent / "SoundBookCF" / ".env",
    REPO.parent / "SoundBookCF" / "studio_app" / ".env",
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


def _file_values(path: Path, allowed_names=KEY_NAMES) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return values
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*\Z", line)
        if match and match.group(1) in allowed_names:
            values[match.group(1)] = match.group(2).strip().strip("\"'")
    return values


def load_base_url() -> str:
    """Resolve ModelHub base URL, rewriting any retired siliconflow.cn URL."""
    raw = (os.environ.get("MODELHUB_BASE_URL") or "").strip()
    if not raw:
        extra = os.environ.get("MODELHUB_KEY_FILE")
        for path in ([Path(extra)] if extra else []) + list(KEY_FILES):
            vals = _file_values(path, allowed_names=("MODELHUB_BASE_URL",))
            if vals.get("MODELHUB_BASE_URL"):
                raw = vals["MODELHUB_BASE_URL"]
                break
    raw = raw.rstrip("/")
    if not raw or "siliconflow.cn" in raw.lower():
        return DEFAULT_BASE_URL
    if raw.endswith("/mcp"):
        raw = raw[:-4] + "/v1"
    if not raw.endswith("/v1"):
        raw = raw + "/v1"
    return raw


def load_keys() -> list[str]:
    """Return MODELHUB_API_KEY, environment first, without duplicates. Never loads SiliconFlow keys."""
    found: list[str] = []
    for name in KEY_NAMES:
        found.extend(_split_keys(os.environ.get(name, "")))
    extra = os.environ.get("MODELHUB_KEY_FILE")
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
    endpoint = f"{load_base_url()}/images/generations"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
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
            item = images[0] if images and isinstance(images[0], dict) else {}
            url = item.get("url")
            b64 = item.get("b64_json")
            if not url and not b64:
                raise SiliconFlowError("response has no image url or b64_json")
            _cooldown[key] = time.monotonic() + 0.5
            if b64:
                import base64
                return base64.b64decode(b64), body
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
            raise SiliconFlowError("no ModelHub key: set MODELHUB_API_KEY")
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
    """Route image generation directly to ModelHub free route (auto/image-free)."""
    width, height = (int(part) for part in size)
    if (width, height) not in KOLORS_SIZES:
        k_size = (1280, 720) if width > height else ((720, 1280) if height > width else (1024, 1024))
        if k_size not in KOLORS_SIZES:
            k_size = (1024, 1024)
    else:
        k_size = (width, height)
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
