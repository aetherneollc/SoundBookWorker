"""fal text-to-audio (music) through the queue API, on fal_client's key, ledger and budget.

    from providers import fal_audio
    fal_audio.text_to_audio(MODEL, prompt, seconds=90, out=path, tag="ming-battle")

A request that was already paid for (same model, prompt, length, seed and options) is copied from
the cache. The price is read from fal before anything is submitted and checked against the budget.
Models billed per piece, per second or per minute are accepted, so the quote is exact.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from decimal import Decimal
from pathlib import Path

import httpx

from . import fal_client

QUEUE_URL = "https://queue.fal.run/"
POLL_SECONDS = 5.0
TIMEOUT_SECONDS = 900.0


def price(model: str, seconds: int) -> Decimal:
    """What one piece of `seconds` length costs with this model."""
    key = fal_client.load_fal_key()
    response = fal_client._request("GET", fal_client.PRICING_URL, key=key, params={"endpoint_id": model})
    body = response.json()
    rows = body.get("prices") if isinstance(body, dict) else body
    for row in rows or []:
        if row.get("endpoint_id") != model:
            continue
        unit, each = str(row.get("unit")), Decimal(str(row["unit_price"]))
        if unit in {"audios", "generations", "requests"}:
            return each
        if unit == "seconds":
            return each * int(seconds)
        if unit == "minutes":
            return each * Decimal(int(seconds)) / Decimal(60)
        if unit == "30 seconds":
            return each * Decimal(-(-int(seconds) // 30))
        raise fal_client.FalClientError(f"{model} is billed per {unit}: the cost of a piece cannot be told in advance")
    raise fal_client.FalClientError(f"no price listed for {model}")


def _audio_url(result) -> str | None:
    """The address of the audio file in a model's answer, wherever the model puts it."""
    if isinstance(result, dict):
        for name in ("audio", "audio_file", "audio_url", "output"):
            found = result.get(name)
            if isinstance(found, str) and found.startswith("http"):
                return found
            if isinstance(found, dict) and str(found.get("url") or "").startswith("http"):
                return found["url"]
        for value in result.values():
            found = _audio_url(value)
            if found:
                return found
    if isinstance(result, list):
        for value in result:
            found = _audio_url(value)
            if found:
                return found
    return None


def text_to_audio(model: str, prompt: str, *, seconds: int, out, tag: str = "", seed: int | None = None,
                  options: dict | None = None, length_field: str = "seconds_total") -> Path:
    """Make a piece of audio from `prompt` and save it at `out` as the model delivers it (wav or
    mp3; the suffix of `out` is replaced by the delivered one). Returns the saved path."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("prompt is empty")
    options = dict(options or {})
    digest = hashlib.sha256(json.dumps(
        [model, prompt, int(seconds), seed, options], sort_keys=True, ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sidecar = {"model": model, "prompt": prompt, "seconds": int(seconds), "seed": seed, "options": options,
               "request_hash": digest, "tag": tag}
    for cached in fal_client.cache_dir().glob(f"{digest}.audio.*"):
        if cached.suffix == ".part":
            continue                    # a download that was cut short; it is taken up again below
        target = out.with_suffix(cached.suffix)
        shutil.copyfile(cached, target)
        _write_sidecar(target, {**sidecar, "cost_usd": "0", "cached": True})
        return target

    key = fal_client.load_fal_key()
    # A queued job is billed whether or not its result is fetched, so its addresses are written
    # down at once: a run that dies while waiting picks the same job up again instead of paying twice.
    job_file = fal_client.cache_dir() / f"{digest}.job.json"
    if job_file.is_file():
        job = json.loads(job_file.read_text(encoding="utf-8"))
        quote = fal_client._money(job.get("cost_usd", "0"))
    else:
        quote = fal_client._money(price(model, seconds))
        fal_client._ensure_budget(quote)
        payload = {"prompt": prompt, length_field: int(seconds), **options}
        if seed is not None:
            payload["seed"] = int(seed)
        payload = {name: value for name, value in payload.items() if value is not None}
        submitted = fal_client._request("POST", QUEUE_URL + model, key=key, json_body=payload, timeout=120.0).json()
        job = {"status_url": submitted.get("status_url"), "response_url": submitted.get("response_url"),
               "request_id": submitted.get("request_id"), "cost_usd": str(quote)}
        if not job["status_url"] or not job["response_url"]:
            raise fal_client.FalClientError("fal queue did not return status and response URLs")
        job_file.parent.mkdir(parents=True, exist_ok=True)
        job_file.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
        fal_client._append_spend(model=model, tag=tag, size=(0, 0), megapixels=Decimal("0"), cost=quote, digest=digest)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    failures = 0
    while True:
        try:
            state = fal_client._request("GET", job["status_url"], key=key, timeout=60.0).json()
            failures = 0
        except fal_client.FalClientError as exc:
            failures += 1
            if exc.status_code is not None or failures > 20:
                raise
            time.sleep(POLL_SECONDS)
            continue
        status = str(state.get("status") or "")
        if status == "COMPLETED":
            break
        if status not in {"IN_QUEUE", "IN_PROGRESS"}:
            raise fal_client.FalClientError(f"fal audio job ended as {status or 'unknown'}")
        if time.monotonic() > deadline:
            raise fal_client.FalClientError("fal audio job timed out")
        time.sleep(POLL_SECONDS)
    result = None
    for attempt in range(6):
        try:
            result = fal_client._request("GET", job["response_url"], key=key, timeout=120.0).json()
            break
        except fal_client.FalClientError as exc:
            if exc.status_code is not None or attempt == 5:
                raise
            time.sleep(POLL_SECONDS)
    url = _audio_url(result)
    if not url:
        raise fal_client.FalClientError("fal audio result has no audio url: " + json.dumps(result)[:300])
    suffix = Path(url.split("?")[0]).suffix.lower()
    if suffix not in {".wav", ".mp3", ".flac", ".ogg", ".m4a"}:
        suffix = ".wav"
    cached = fal_client.cache_dir() / f"{digest}.audio{suffix}"
    _download(url, cached)
    target = out.with_suffix(suffix)
    shutil.copyfile(cached, target)
    _write_sidecar(target, {**sidecar, "cost_usd": str(quote), "cached": False})
    return target


def _download(url: str, cached: Path, attempts: int = 12) -> None:
    """Fetch a large file over a slow or dropping line: it is written to <name>.part, a broken
    transfer is taken up where it stopped (HTTP Range), and only a whole file gets the real name."""
    part = cached.with_name(cached.name + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    problem = ""
    for attempt in range(attempts):
        have = part.stat().st_size if part.is_file() else 0
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with httpx.stream("GET", url, headers=headers, timeout=httpx.Timeout(120.0, connect=20.0),
                              follow_redirects=True) as stream:
                if stream.status_code == 416 and have:
                    break                               # nothing left to fetch: the part is the whole file
                if stream.status_code >= 400:
                    raise fal_client.FalClientError(f"audio download failed: HTTP {stream.status_code}")
                resumed = stream.status_code == 206
                with open(part, "ab" if resumed else "wb") as handle:
                    for chunk in stream.iter_bytes():
                        handle.write(chunk)
            break
        except httpx.HTTPError as exc:
            problem = f"{type(exc).__name__}: {exc}"
            time.sleep(min(30.0, 3.0 * (attempt + 1)))
    else:
        raise fal_client.FalClientError(f"audio download kept failing: {problem}")
    part.replace(cached)


def _write_sidecar(out: Path, data: dict) -> None:
    Path(str(out) + ".json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
