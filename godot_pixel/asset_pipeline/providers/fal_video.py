"""fal image-to-video through the queue API, on fal_client's key, ledger and budget.

    from providers import fal_video
    fal_video.image_to_video(MODEL, prompt, image, seconds=5, out=path, tag="hero-walk")

A request that was already paid for (same model, prompt, image, length and options) is copied
from the cache. The price is read from fal before anything is submitted and checked against the
budget; only models billed per second are accepted, so the quote is exact.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import time
from decimal import Decimal
from pathlib import Path

import httpx
from PIL import Image

from . import fal_client

QUEUE_URL = "https://queue.fal.run/"
POLL_SECONDS = 6.0
TIMEOUT_SECONDS = 1200.0


def price_per_second(model: str) -> Decimal:
    key = fal_client.load_fal_key()
    response = fal_client._request("GET", fal_client.PRICING_URL, key=key, params={"endpoint_id": model})
    body = response.json()
    rows = body.get("prices") if isinstance(body, dict) else body
    for row in rows or []:
        if row.get("endpoint_id") == model:
            if str(row.get("unit")) != "seconds":
                raise fal_client.FalClientError(f"{model} is billed per {row.get('unit')}, not per second")
            return Decimal(str(row["unit_price"]))
    raise fal_client.FalClientError(f"no price listed for {model}")


def _data_uri(image) -> tuple[str, str]:
    """JPEG data URI for the start frame plus a hash of its pixels (the upload endpoint is unusable)."""
    picture = image if isinstance(image, Image.Image) else Image.open(image)
    picture = picture.convert("RGB")
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=93)
    digest = hashlib.sha256(picture.tobytes()).hexdigest()
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"), digest


def image_to_video(model: str, prompt: str, image, *, seconds: int = 5, out, tag: str = "",
                   options: dict | None = None) -> Path:
    """Animate `image` with `prompt` and save the clip at `out` (mp4). Returns `out`."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("prompt is empty")
    options = dict(options or {})
    uri, image_hash = _data_uri(image)
    digest = hashlib.sha256(json.dumps(
        [model, prompt, int(seconds), image_hash, options], sort_keys=True, ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cached = fal_client.cache_dir() / f"{digest}.mp4"
    sidecar = {"model": model, "prompt": prompt, "seconds": int(seconds), "options": options,
               "request_hash": digest, "tag": tag}
    if cached.is_file():
        shutil.copyfile(cached, out)
        _write_sidecar(out, {**sidecar, "cost_usd": "0", "cached": True})
        return out

    key = fal_client.load_fal_key()
    # A queued job is billed whether or not its result is fetched, so its URLs are written down
    # at once: a run that dies while waiting picks the same job up again instead of paying twice.
    job_file = fal_client.cache_dir() / f"{digest}.job.json"
    if job_file.is_file():
        job = json.loads(job_file.read_text(encoding="utf-8"))
        quote = fal_client._money(job.get("cost_usd", "0"))
    else:
        quote = fal_client._money(price_per_second(model) * int(seconds))
        fal_client._ensure_budget(quote)
        # Models name their length field differently; an option set to None drops that field.
        payload = {"prompt": prompt, "image_url": uri, "duration": str(int(seconds)), **options}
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
            # The network drops now and then; the job itself keeps running on fal.
            failures += 1
            if exc.status_code is not None or failures > 20:
                raise
            time.sleep(POLL_SECONDS)
            continue
        status = str(state.get("status") or "")
        if status == "COMPLETED":
            break
        if status not in {"IN_QUEUE", "IN_PROGRESS"}:
            raise fal_client.FalClientError(f"fal video job ended as {status or 'unknown'}")
        if time.monotonic() > deadline:
            raise fal_client.FalClientError("fal video job timed out")
        time.sleep(POLL_SECONDS)
    result = _fetch_json(job["response_url"], key)
    video = result.get("video") if isinstance(result, dict) else None
    url = video.get("url") if isinstance(video, dict) else None
    if not url:
        raise fal_client.FalClientError("fal video result has no video url")
    with httpx.stream("GET", url, timeout=httpx.Timeout(300.0, connect=20.0), follow_redirects=True) as stream:
        if stream.status_code >= 400:
            raise fal_client.FalClientError(f"video download failed: HTTP {stream.status_code}")
        cached.parent.mkdir(parents=True, exist_ok=True)
        with open(cached, "wb") as handle:
            for chunk in stream.iter_bytes():
                handle.write(chunk)
    shutil.copyfile(cached, out)
    _write_sidecar(out, {**sidecar, "cost_usd": str(quote), "cached": False})
    return out


def _fetch_json(url: str, key: str, attempts: int = 6):
    for attempt in range(attempts):
        try:
            return fal_client._request("GET", url, key=key, timeout=120.0).json()
        except fal_client.FalClientError as exc:
            if exc.status_code is not None or attempt == attempts - 1:
                raise
            time.sleep(POLL_SECONDS)


def _write_sidecar(out: Path, data: dict) -> None:
    Path(str(out) + ".json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
