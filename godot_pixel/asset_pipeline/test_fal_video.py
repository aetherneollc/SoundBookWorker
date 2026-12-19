"""Mocked fal video jobs: what the ledger says at each stage, and what the cache will accept."""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers import fal_client, fal_video  # noqa: E402

MODEL = "fal-ai/minimax/hailuo-02-fast/image-to-video"
CLIP = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 500


class _Json:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Stream:
    """One answer to the clip download. `cut` drops the connection after that many bytes."""

    def __init__(self, body=CLIP, status=200, declared=None, cut=None):
        self.status_code = status
        self._body = body
        self._cut = cut
        self.headers = {"content-length": str(len(body) if declared is None else declared)}
        self.num_bytes_downloaded = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        sent = self._body if self._cut is None else self._body[: self._cut]
        for start in range(0, len(sent), 64):
            chunk = sent[start:start + 64]
            self.num_bytes_downloaded += len(chunk)
            yield chunk
        if self._cut is not None:
            raise httpx.ReadError("connection dropped")


class _Fal:
    """Stands in for fal: counts submissions, and answers status polls and downloads from a script."""

    def __init__(self, monkeypatch, tmp_path, statuses=("COMPLETED",), downloads=None):
        self.submitted = 0
        self.statuses = list(statuses)
        self.downloads = list(downloads if downloads is not None else [_Stream()])
        self.ledger = tmp_path / "ledger.json"
        self.cache = tmp_path / "cache" / "fal"  # where fal_client.cache_dir() puts its files
        monkeypatch.setenv("PIXEL_FAL_LEDGER", str(self.ledger))
        monkeypatch.setenv("PIXEL_FAL_CACHE", str(tmp_path / "cache"))
        monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "1.00")
        monkeypatch.setattr(fal_client, "load_fal_key", lambda: "unit-test-key")
        monkeypatch.setattr(fal_client, "_request", self._request)
        monkeypatch.setattr(fal_video.httpx, "stream", lambda *a, **k: self.downloads.pop(0))
        monkeypatch.setattr(fal_video.time, "sleep", lambda seconds: None)

    def _request(self, method, url, *, key, json_body=None, params=None, timeout=60.0):
        if url == fal_client.PRICING_URL:
            return _Json({"prices": [{"endpoint_id": MODEL, "unit": "seconds", "unit_price": "0.05"}]})
        if method == "POST":
            self.submitted += 1
            return _Json({"status_url": "https://q/status", "response_url": "https://q/result", "request_id": "r1"})
        if url == "https://q/status":
            return _Json({"status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]})
        return _Json({"video": {"url": "https://cdn/clip.mp4"}})

    def entries(self):
        return json.loads(self.ledger.read_text(encoding="utf-8"))["entries"]

    def film(self, tmp_path, name="out.mp4"):
        start = Image.new("RGB", (32, 32), (200, 30, 90))
        return fal_video.image_to_video(MODEL, "a man walks", start, seconds=6, out=tmp_path / name, tag="t-walk")


def test_ledger_follows_the_job_from_submitted_to_completed(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path, statuses=("IN_QUEUE", "IN_PROGRESS", "COMPLETED"))
    seen = []
    plain = fal._request

    def watch(method, url, **kwargs):
        if url == "https://q/status":
            seen.append(fal.entries()[-1]["status"])
        return plain(method, url, **kwargs)

    monkeypatch.setattr(fal_client, "_request", watch)
    out = fal.film(tmp_path)
    assert out.read_bytes() == CLIP
    # While fal was still working the entry said so, and the money already counted.
    assert seen == ["SUBMITTED", "SUBMITTED", "SUBMITTED"]
    entry = fal.entries()[-1]
    assert entry["status"] == "COMPLETED" and entry["finished"]
    assert entry["estimated_cost_usd"] == pytest.approx(0.30)
    assert fal_client._spent(fal.entries()) == Decimal("0.3")
    assert not list(fal.cache.glob("*.part"))

    # The same request again is a cache hit: nothing submitted, nothing added to the ledger.
    fal.film(tmp_path, "again.mp4")
    assert fal.submitted == 1 and len(fal.entries()) == 1
    assert json.loads((tmp_path / "again.mp4.json").read_text(encoding="utf-8"))["cached"] is True


def test_a_job_that_fails_is_recorded_as_failed_and_still_counts(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path, statuses=("IN_PROGRESS", "ERROR"))
    with pytest.raises(fal_client.FalClientError, match="ended as ERROR"):
        fal.film(tmp_path)
    assert fal.entries()[-1]["status"] == "FAILED"
    # Counted until the bill shows otherwise, so a failing model cannot run past the budget.
    assert fal_client._spent(fal.entries()) == Decimal("0.3")
    assert fal_client._spent([{**fal.entries()[-1], "status": "NOT_CHARGED"}]) == Decimal("0")
    assert not (tmp_path / "out.mp4").exists()


def test_a_download_that_is_cut_off_is_retried_and_never_reaches_the_cache(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path, downloads=[_Stream(cut=200), _Stream(declared=len(CLIP) + 50), _Stream()])
    out = fal.film(tmp_path)
    assert out.read_bytes() == CLIP
    assert fal.submitted == 1
    assert fal.entries()[-1]["status"] == "COMPLETED"
    assert len(list(fal.cache.glob("*.mp4"))) == 1 and not list(fal.cache.glob("*.part"))


def test_when_the_clip_never_arrives_the_next_run_fetches_the_same_paid_job(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path, downloads=[_Stream(cut=100) for _ in range(4)])
    with pytest.raises(fal_client.FalClientError, match="video download failed"):
        fal.film(tmp_path)
    assert fal.entries()[-1]["status"] == "DOWNLOAD_FAILED"
    assert not list(fal.cache.glob("*.mp4")) and not list(fal.cache.glob("*.part"))

    fal.downloads = [_Stream()]
    out = fal.film(tmp_path)
    assert out.read_bytes() == CLIP
    # Not bought twice: one submission, one ledger entry, now completed.
    assert fal.submitted == 1 and len(fal.entries()) == 1
    assert fal.entries()[-1]["status"] == "COMPLETED"


def test_a_refused_download_is_not_asked_for_again(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path, downloads=[_Stream(status=403), _Stream()])
    with pytest.raises(fal_client.FalClientError, match="HTTP 403"):
        fal.film(tmp_path)
    assert len(fal.downloads) == 1


def test_a_half_file_left_in_the_cache_by_an_older_version_is_not_a_hit(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path)
    fal.film(tmp_path)
    cached = next(fal.cache.glob("*.mp4"))
    job = next(fal.cache.glob("*.job.json"))
    cached.write_bytes(b"\x00\x00")  # what a cut-off download used to leave
    fal.downloads = [_Stream()]
    out = fal.film(tmp_path, "second.mp4")
    assert out.read_bytes() == CLIP and cached.read_bytes() == CLIP
    # The job file was still there, so the clip was fetched again without a new submission.
    assert job.is_file() and fal.submitted == 1

    assert fal_video._is_video(cached)
    text = tmp_path / "page.mp4"
    text.write_bytes(b"<html>not found</html>")
    assert not fal_video._is_video(text)
    assert not fal_video._is_video(tmp_path / "missing.mp4")


def test_budget_counts_a_job_from_the_moment_it_is_submitted(monkeypatch, tmp_path):
    fal = _Fal(monkeypatch, tmp_path)
    monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "0.50")
    fal_client._append_spend(model=MODEL, tag="other", size=(0, 0), megapixels=Decimal("0"), cost=Decimal("0.30"),
                             digest="someone-else", status="SUBMITTED")
    with pytest.raises(fal_client.BudgetExceededError):
        fal.film(tmp_path)
    assert fal.submitted == 0
