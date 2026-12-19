"""fal.ai FLUX.2 Klein client with a content-hash cache, a spend ledger, and a hard budget.

``FAL_KEY`` is read from the environment or from a gitignored ``.env`` / ``.dev.vars``.
The key is never printed, logged, written to the ledger, the cache, or an exception.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import httpx
from PIL import Image


PIPELINE = Path(__file__).resolve().parents[1]
REPO = PIPELINE.parents[1]
LEDGER_PATH = PIPELINE / "ledger.json"
T2I_MODEL = "fal-ai/flux-2/klein/4b"
EDIT_MODEL = "fal-ai/flux-2/klein/4b/edit"
# Published output-megapixel rates checked against api.fal.ai on 2026-12-02.
# A live pricing response replaces these before a paid call.
DEFAULT_USD_PER_MP = {
    T2I_MODEL: Decimal("0.005"),
    EDIT_MODEL: Decimal("0.010"),
}
DEFAULT_BUDGET_USD = Decimal("2.0")
PRICING_URL = "https://api.fal.ai/v1/models/pricing"
RUN_HOSTS = ("https://fal.run/", "https://falrun.com/")
UPLOAD_URL = "https://rest.fal.ai/storage/upload/initiate?storage_type=gcs"
USER_AGENT = "soundbook-pixel-fal/1.0"
KEY_FILES = (
    REPO / ".env",
    REPO / ".dev.vars",
    REPO.parent / "SoundBookCF" / ".env",
    REPO.parent / "SoundBookCF" / ".dev.vars",
)
_KEY_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*\Z")
_AUTH_HEADER = re.compile(r"(?i)(authorization\s*[:=]\s*(?:key|bearer)\s+)\S+")
_FAL_KEY_SHAPE = re.compile(r"\b[0-9a-fA-F]{8,}-[0-9a-fA-F-]{8,}:[A-Za-z0-9_\-]{6,}\b")
_PRICE: dict[str, Decimal] = {}


class FalClientError(RuntimeError):
    """A Klein call failed. ``status_code`` is the HTTP status when fal answered."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class BudgetExceededError(FalClientError):
    """The quote would push the ledger past ``PIXEL_FAL_BUDGET_USD``."""


class FalKeyMissingError(FalClientError):
    """``FAL_KEY`` is not in the environment or a gitignored env file."""


def redact(text, key: str = "") -> str:
    """Remove the fal key and anything that looks like one from ``text``."""
    value = "" if text is None else str(text)
    secrets = [key, os.environ.get("FAL_KEY", "")]
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    value = _AUTH_HEADER.sub(r"\1[redacted]", value)
    value = _FAL_KEY_SHAPE.sub("[redacted]", value)
    return value


def ledger_path() -> Path:
    override = os.environ.get("PIXEL_FAL_LEDGER", "").strip()
    return Path(override) if override else LEDGER_PATH


def cache_dir() -> Path:
    override = os.environ.get("PIXEL_FAL_CACHE", "").strip() or os.environ.get("PIXEL_PROVIDER_CACHE", "").strip()
    root = Path(override) if override else PIPELINE / ".cache"
    return root / "fal"


def budget_limit() -> Decimal:
    raw = os.environ.get("PIXEL_FAL_BUDGET_USD", "").strip() or str(DEFAULT_BUDGET_USD)
    return _money(raw)


def load_fal_key() -> str:
    """Return ``FAL_KEY`` from the environment, or from the first env file that sets it."""
    current = os.environ.get("FAL_KEY", "").strip().strip("\"'")
    if current:
        return current
    paths: list[Path] = []
    extra = os.environ.get("FAL_KEY_FILE", "").strip()
    if extra:
        paths.append(Path(extra))
    paths.extend(KEY_FILES)
    for path in paths:
        value = _read_env_value(path, "FAL_KEY")
        if value:
            return value
    raise FalKeyMissingError(
        "FAL_KEY is not set. Add it to the environment or a gitignored .env file."
    )


def read_ledger() -> dict:
    """Return the ledger dict. Missing files are an empty book and are not created."""
    return _read_ledger(ledger_path())


def klein_t2i(prompt, *, size=(1024, 1024), seed=None, out, tag="") -> Path:
    """Generate one Klein image and save it at ``out``. Cache hits cost nothing."""
    return _generate(T2I_MODEL, prompt, images=None, size=size, seed=seed, out=out, tag=tag)


def klein_edit(prompt, images, *, size=(1024, 1024), seed=None, out, tag="") -> Path:
    """Edit ``images`` (1 to 4 paths, URLs, or PIL images) with Klein and save ``out``."""
    if isinstance(images, (str, Path, Image.Image)):
        images = [images]
    images = list(images)
    if not 1 <= len(images) <= 4:
        raise ValueError("klein_edit accepts 1 to 4 images")
    return _generate(EDIT_MODEL, prompt, images=images, size=size, seed=seed, out=out, tag=tag)


def _generate(model, prompt, *, images, size, seed, out, tag) -> Path:
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("prompt is empty")
    width, height = _check_size(size)
    resolved_seed = _resolve_seed(seed)
    tokens = [_image_token(item) for item in images] if images else []
    digest = _request_hash(model, prompt, (width, height), resolved_seed, tokens)
    out = Path(out)
    cached = cache_dir() / f"{digest}.png"
    if cached.is_file():
        _copy_png(cached, out)
        _write_sidecar(
            out, model=model, prompt=prompt, size=(width, height), seed=resolved_seed,
            digest=digest, cost=Decimal("0"), megapixels=_megapixels(width, height),
            tag=tag, cached=True,
        )
        return out

    key = load_fal_key()
    price = _price_per_mp(model, key)
    quote, megapixels = _quote((width, height), price)
    _ensure_budget(quote)
    payload = _payload(model, prompt, (width, height), resolved_seed)
    if images is not None:
        payload["image_urls"] = _resolve_image_urls(images, key)
    body = _run_model(model, payload, key)
    url = _image_url(body)
    data = _download_image(url)
    try:
        with Image.open(io.BytesIO(data)) as incoming:
            incoming.load()
            image = incoming.convert("RGBA")
    except Exception as exc:
        _append_spend(
            model=model, tag=tag, size=(width, height), megapixels=megapixels,
            cost=quote, digest=digest,
        )
        raise FalClientError(redact(f"fal returned an unreadable image: {type(exc).__name__}", key)) from None
    actual = (image.width, image.height)
    actual_cost, actual_mp = _quote(actual, price)
    _append_spend(
        model=model, tag=tag, size=actual, megapixels=actual_mp, cost=actual_cost, digest=digest,
    )
    cache_dir().mkdir(parents=True, exist_ok=True)
    _store_png(image, cached)
    _store_png(image, out)
    _write_sidecar(
        out, model=model, prompt=prompt, size=actual, seed=resolved_seed, digest=digest,
        cost=actual_cost, megapixels=actual_mp, tag=tag, cached=False,
    )
    return out


def _payload(model, prompt, size, seed) -> dict:
    width, height = size
    steps = 4
    body = {
        "prompt": prompt,
        "image_size": {"width": width, "height": height},
        "seed": int(seed),
        "num_inference_steps": steps,
        "num_images": 1,
        "output_format": "png",
        "enable_safety_checker": True,
        "sync_mode": True,
    }
    if model == EDIT_MODEL:
        body["num_inference_steps"] = steps
    return body


def _run_model(model: str, payload: dict, key: str) -> dict:
    last: FalClientError | None = None
    for index, host in enumerate(RUN_HOSTS):
        try:
            response = _request("POST", host + model, key=key, json_body=payload, timeout=180.0)
            return response.json()
        except FalClientError as exc:
            last = exc
            connect_failure = exc.status_code is None and "Connect" in str(exc)
            if connect_failure and index == 0:
                continue
            raise
    raise last or FalClientError("fal request failed")


def _request(method, url, *, key, json_body=None, params=None, timeout=60.0):
    headers = {
        "Authorization": "Key " + key,
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    try:
        response = httpx.request(
            method, url, json=json_body, params=params, headers=headers,
            timeout=httpx.Timeout(timeout, connect=20.0), follow_redirects=True,
        )
    except Exception as exc:
        raise FalClientError(redact(f"{type(exc).__name__}: {exc}", key)) from None
    if response.status_code >= 400:
        detail = redact(response.text[:300], key)
        raise FalClientError(f"HTTP {response.status_code}: {detail}", status_code=response.status_code)
    return response


def _download_image(url: str) -> bytes:
    if not isinstance(url, str) or not url:
        raise FalClientError("fal response has no image")
    if url.startswith("data:"):
        try:
            encoded = url.split(",", 1)[1]
            return _b64decode(encoded)
        except Exception:
            raise FalClientError("fal response image could not be decoded") from None
    last = "ConnectError"
    for attempt in range(3):
        try:
            response = httpx.get(
                url, headers={"User-Agent": USER_AGENT}, timeout=httpx.Timeout(60.0, connect=20.0),
                follow_redirects=True,
            )
        except Exception as exc:
            last = type(exc).__name__
            time.sleep(0.4 * (attempt + 1))
            continue
        if response.status_code >= 400:
            raise FalClientError(
                f"image download failed: HTTP {response.status_code}", status_code=response.status_code,
            )
        return response.content
    try:
        import urllib.request
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except Exception:
        raise FalClientError(redact(f"image download failed: {last}")) from None


def _upload(data: bytes, key: str, name: str) -> str:
    response = _request(
        "POST", UPLOAD_URL, key=key,
        json_body={"file_name": name or "ref.png", "content_type": "image/png"},
        timeout=60.0,
    )
    try:
        info = response.json()
        upload_url = info["upload_url"]
        file_url = info["file_url"]
    except Exception:
        raise FalClientError("fal upload did not return a file url") from None
    try:
        put = httpx.put(
            upload_url, content=data, headers={"Content-Type": "image/png"},
            timeout=httpx.Timeout(60.0, connect=20.0),
        )
    except Exception as exc:
        raise FalClientError(redact(f"fal upload failed: {type(exc).__name__}", key)) from None
    if put.status_code >= 400:
        raise FalClientError(f"fal upload failed: HTTP {put.status_code}", status_code=put.status_code)
    if not isinstance(file_url, str) or not file_url:
        raise FalClientError("fal upload did not return a file url")
    return file_url


def _resolve_image_urls(images, key: str) -> list[str]:
    urls = []
    for index, item in enumerate(images):
        if isinstance(item, str) and item.startswith(("http://", "https://", "data:")):
            urls.append(item)
            continue
        data, name = _image_bytes(item)
        urls.append(_upload(data, key, name or f"ref-{index}.png"))
    return urls


def _image_bytes(item) -> tuple[bytes, str]:
    if isinstance(item, Image.Image):
        buffer = io.BytesIO()
        item.convert("RGBA").save(buffer, format="PNG")
        return buffer.getvalue(), "ref.png"
    path = Path(item)
    if not path.is_file():
        raise FileNotFoundError(f"image not found: {path.name}")
    return path.read_bytes(), path.name


def _image_token(item) -> str:
    if isinstance(item, str) and item.startswith(("http://", "https://", "data:")):
        raw = item.encode("utf-8")
    else:
        raw, _name = _image_bytes(item)
    return hashlib.sha256(raw).hexdigest()


def _price_per_mp(model: str, key: str) -> Decimal:
    override = os.environ.get("PIXEL_FAL_USD_PER_MP", "").strip()
    if override:
        return _money(override)
    cached = _PRICE.get(model)
    if cached is not None:
        return cached
    fallback = DEFAULT_USD_PER_MP.get(model, Decimal("0.01"))
    try:
        response = _request("GET", PRICING_URL, key=key, params={"endpoint_id": model}, timeout=30.0)
        payload = response.json()
    except FalClientError as exc:
        if exc.status_code in (401, 402, 403):
            raise
        _PRICE[model] = fallback
        return fallback
    except Exception:
        _PRICE[model] = fallback
        return fallback
    price = _parse_price(payload, model)
    if price is None:
        price = fallback
    _PRICE[model] = price
    return price


def _parse_price(payload, model: str) -> Decimal | None:
    if not isinstance(payload, dict):
        return None
    prices = payload.get("prices")
    if not isinstance(prices, list):
        return None
    match = None
    for item in prices:
        if isinstance(item, dict) and item.get("endpoint_id") == model:
            match = item
            break
    if match is None and len(prices) == 1 and isinstance(prices[0], dict):
        match = prices[0]
    if not isinstance(match, dict) or match.get("unit_price") is None:
        return None
    currency = str(match.get("currency") or "USD")
    if currency.upper() != "USD":
        return None
    unit = str(match.get("unit") or "megapixels").lower()
    if "megapixel" not in unit and unit not in {"mp", "megapixel"}:
        return None
    return _money(match["unit_price"])


def _ensure_budget(quote: Decimal) -> None:
    limit = budget_limit()
    with _file_lock(ledger_path().with_suffix(".lock")):
        spent = _spent(_read_ledger(ledger_path())["entries"])
    if spent + quote > limit:
        raise BudgetExceededError(
            "Refusing fal call: estimated $%s plus $%s already committed exceeds the $%s budget."
            % (_plain(quote), _plain(spent), _plain(limit))
        )


def _append_spend(*, model, tag, size, megapixels, cost, digest, status="COMPLETED") -> None:
    entry = {
        "time": _now(),
        "model": model,
        "tag": str(tag or ""),
        "size": [int(size[0]), int(size[1])],
        "megapixels": float(megapixels),
        "estimated_cost_usd": float(cost),
        "input_hash": digest,
        "status": status,
    }
    path = ledger_path()

    def add(book: dict) -> None:
        book.setdefault("entries", []).append(entry)

    _update_ledger(path, add)


# A job in one of these states can still be picked up by a later run and finish.
_OPEN_STATES = ("SUBMITTED", "TIMED_OUT", "DOWNLOAD_FAILED")


def mark_spend(digest: str, status: str) -> None:
    """Move this request's newest unfinished entry on to how the job ended."""
    path = ledger_path()
    if not path.exists():
        return

    def move(book: dict) -> None:
        for entry in reversed(book.get("entries", [])):
            if isinstance(entry, dict) and entry.get("input_hash") == digest and entry.get("status") in _OPEN_STATES:
                entry["status"] = status
                entry["finished"] = _now()
                return

    _update_ledger(path, move)


def _update_ledger(path: Path, mutator) -> dict:
    with _file_lock(path.with_suffix(".lock")):
        book = _read_ledger(path)
        mutator(book)
        _write_ledger(path, book)
        return book


def _read_ledger(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "entries": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise FalClientError(f"ledger could not be read: {path.name}") from None
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise FalClientError(f"ledger could not be read: {path.name}")
    data.setdefault("version", 1)
    return data


def _write_ledger(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _spent(entries) -> Decimal:
    total = Decimal("0")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        # Money counts from the moment a job is submitted: fal bills a queued job whether or not
        # its result is fetched. Only an entry reconciled as not charged is left out.
        if entry.get("status") == "NOT_CHARGED":
            continue
        total += _money(entry.get("estimated_cost_usd") or 0)
    return total


def _quote(size, price_per_mp: Decimal) -> tuple[Decimal, Decimal]:
    megapixels = _megapixels(size[0], size[1])
    cost = (megapixels * price_per_mp).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return cost, megapixels


def _megapixels(width, height) -> Decimal:
    value = (Decimal(int(width)) * Decimal(int(height))) / Decimal(1_000_000)
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _money(value) -> Decimal:
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except Exception:
        raise ValueError("invalid dollar amount") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("invalid dollar amount")
    return amount


def _plain(amount: Decimal) -> str:
    return format(amount.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), "f")


def _request_hash(model, prompt, size, seed, tokens) -> str:
    payload = {
        "model": model,
        "prompt": prompt,
        "size": [int(size[0]), int(size[1])],
        "seed": int(seed),
        "steps": 4,
        "images": list(tokens),
        "output_format": "png",
        "num_images": 1,
        "sync_mode": True,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _resolve_seed(seed) -> int:
    if seed is None:
        return random.SystemRandom().randrange(0, 2_147_483_647)
    return int(seed)


def _check_size(size) -> tuple[int, int]:
    width, height = int(size[0]), int(size[1])
    if width < 1 or height < 1 or width > 14142 or height > 14142:
        raise ValueError(f"invalid size: {size!r}")
    return width, height


def _image_url(payload) -> str:
    if not isinstance(payload, dict):
        raise FalClientError("fal response has no image")
    images = payload.get("images")
    if isinstance(images, list) and images:
        first = images[0]
        if isinstance(first, dict) and first.get("url"):
            return str(first["url"])
        if isinstance(first, str) and first:
            return first
    image = payload.get("image")
    if isinstance(image, dict) and image.get("url"):
        return str(image["url"])
    raise FalClientError("fal response has no image")


def _copy_png(source: Path, out: Path) -> None:
    with Image.open(source) as image:
        image.load()
        _store_png(image.convert("RGBA"), out)


def _store_png(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    image.convert("RGBA").save(temporary, format="PNG")
    os.replace(temporary, path)


def _write_sidecar(out, *, model, prompt, size, seed, digest, cost, megapixels, tag, cached) -> None:
    sidecar = {
        "provider": "fal",
        "model": model,
        "prompt": prompt,
        "size": [int(size[0]), int(size[1])],
        "seed": int(seed),
        "input_hash": digest,
        "estimated_cost_usd": float(cost),
        "megapixels": float(megapixels),
        "tag": str(tag or ""),
        "cached": bool(cached),
    }
    path = out.with_suffix(out.suffix + ".json")
    path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_env_value(path: Path, name: str) -> str:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return ""
    for line in lines:
        match = _KEY_LINE.match(line)
        if match and match.group(1) == name:
            return match.group(2).strip().strip("\"'")
    return ""


def _b64decode(text: str) -> bytes:
    import base64
    return base64.b64decode(text)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _file_lock(path: Path):
    return _Lock(path)


class _Lock:
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        if os.name == "nt":
            import msvcrt
            if self.handle.seek(0, os.SEEK_END) == 0:
                self.handle.write(b"\0")
                self.handle.flush()
            self.handle.seek(0)
            deadline = time.monotonic() + 30.0
            while True:
                try:
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise FalClientError("ledger lock timed out") from None
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.handle is None:
            return False
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()
        return False
