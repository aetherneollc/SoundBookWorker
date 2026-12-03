"""Offline unit tests for ``providers/gemini_client.py`` (plus optional live check)."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import urllib.error
from email.message import Message
from pathlib import Path

import pytest
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers import gemini_client  # noqa: E402


FAKE_AQ_KEY = "AQ.UnitTestSecretKey1234567890_AbCdEf"
FAKE_AIZA_KEY = "AIzaSyUnitTestSecretKey1234567890_XyZ"


def _make_image_bytes(color=(40, 120, 200, 255), size=(12, 10), fmt="PNG") -> bytes:
    buf = io.BytesIO()
    mode = "RGB" if fmt.upper() == "JPEG" else "RGBA"
    fill = color[:3] if mode == "RGB" else color
    Image.new(mode, size, fill).save(buf, format=fmt)
    return buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, payload: dict | str):
        if isinstance(payload, dict):
            self._raw = json.dumps(payload).encode("utf-8")
        else:
            self._raw = payload.encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    monkeypatch.setattr(gemini_client, "KEY_FILES", ())
    monkeypatch.setenv("PIXEL_GEMINI_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("GEMINI_KEY_FILE", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_AQ_KEY)


def test_build_endpoint_switches_between_vertex_express_and_ai_studio():
    url_aq, headers_aq, kind_aq = gemini_client.build_endpoint(
        model="gemini-2.5-flash-image", api_key=FAKE_AQ_KEY
    )
    assert kind_aq == "vertex_express"
    assert url_aq.startswith(
        "https://aiplatform.googleapis.com/v1beta1/publishers/google/models/gemini-2.5-flash-image:generateContent?key="
    )
    assert FAKE_AQ_KEY in url_aq
    assert "x-goog-api-key" not in {k.lower() for k in headers_aq}

    url_aiza, headers_aiza, kind_aiza = gemini_client.build_endpoint(
        model="gemini-2.5-flash-image", api_key=FAKE_AIZA_KEY
    )
    assert kind_aiza == "ai_studio"
    assert url_aiza == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent"
    assert "key=" not in url_aiza
    assert headers_aiza.get("x-goog-api-key") == FAKE_AIZA_KEY


def test_t2i_generates_png_caches_and_never_leaks_secret(monkeypatch, tmp_path):
    sample_jpeg = _make_image_bytes(color=(210, 80, 40, 255), size=(16, 12), fmt="JPEG")
    b64_jpeg = base64.b64encode(sample_jpeg).decode("ascii")
    captured_requests = []

    def fake_urlopen(req, timeout=0):
        captured_requests.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode("utf-8")), timeout))
        return _FakeHttpResponse({
            "candidates": [{
                "finishReason": "STOP",
                "content": {
                    "parts": [
                        {"text": "Generated sprite"},
                        {"inlineData": {"mimeType": "image/jpeg", "data": b64_jpeg}},
                    ]
                },
            }]
        })

    monkeypatch.setattr(gemini_client.urllib.request, "urlopen", fake_urlopen)

    out1 = tmp_path / "sprite1.png"
    saved = gemini_client.gemini_t2i(
        "16-bit pixel raincoat character on green background",
        aspect_ratio="1:1",
        out=out1,
        tag="unit-t2i",
    )
    assert saved == out1
    assert out1.is_file()
    assert len(captured_requests) == 1

    sent_url, _headers, sent_body, _timeout = captured_requests[0]
    assert "aiplatform.googleapis.com/v1beta1/publishers/google/models/gemini-2.5-flash-image:generateContent" in sent_url
    assert sent_body["generationConfig"]["responseModalities"] == ["TEXT", "IMAGE"]
    assert sent_body["generationConfig"]["imageConfig"] == {"aspectRatio": "1:1"}
    assert sent_body["contents"][0]["parts"] == [{"text": "16-bit pixel raincoat character on green background"}]

    # Output is always normalized to valid RGBA PNG even if inlineData was JPEG.
    with Image.open(out1) as decoded:
        assert decoded.format == "PNG"
        assert decoded.size == (16, 12)

    sidecar = gemini_client.read_sidecar(out1)
    assert sidecar["provider"] == "gemini"
    assert sidecar["model"] == "gemini-2.5-flash-image"
    assert sidecar["endpoint_type"] == "vertex_express"
    assert sidecar["cached"] is False
    assert FAKE_AQ_KEY not in json.dumps(sidecar)

    # Second identical call hits local content-hash cache with zero network traffic.
    out2 = tmp_path / "sprite2.png"
    gemini_client.gemini_t2i(
        "16-bit pixel raincoat character on green background",
        aspect_ratio="1:1",
        out=out2,
        tag="unit-t2i",
    )
    assert len(captured_requests) == 1
    assert gemini_client.read_sidecar(out2)["cached"] is True


def test_reference_guided_edit_encodes_pil_bytes_and_path(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_AIZA_KEY)
    ref_pil = Image.new("RGBA", (8, 8), (0, 255, 0, 255))
    ref_bytes = _make_image_bytes(color=(10, 20, 30, 255), size=(6, 6), fmt="PNG")
    ref_path = tmp_path / "ref_sheet.png"
    ref_path.write_bytes(_make_image_bytes(color=(90, 90, 90, 255), size=(10, 10), fmt="PNG"))

    returned_png = _make_image_bytes(color=(120, 200, 80, 255), size=(24, 24), fmt="PNG")
    captured = []

    def fake_urlopen(req, timeout=0):
        captured.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode("utf-8"))))
        return _FakeHttpResponse({
            "candidates": [{
                "finishReason": "STOP",
                "content": {
                    "parts": [{
                        "inlineData": {
                            "mimeType": "image/png",
                            "data": base64.b64encode(returned_png).decode("ascii"),
                        }
                    }]
                },
            }]
        })

    monkeypatch.setattr(gemini_client.urllib.request, "urlopen", fake_urlopen)

    out = tmp_path / "edited.png"
    gemini_client.gemini_edit(
        "Turn character 45 degrees while preserving outfit colors",
        [ref_pil, ref_bytes, ref_path],
        response_modalities=("IMAGE",),
        out=out,
    )
    assert len(captured) == 1
    url, headers, payload = captured[0]
    assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent"
    lowered_headers = {k.lower(): v for k, v in headers.items()}
    assert lowered_headers.get("x-goog-api-key") == FAKE_AIZA_KEY

    parts = payload["contents"][0]["parts"]
    assert len(parts) == 4
    for idx in range(3):
        assert parts[idx]["inlineData"]["mimeType"] == "image/png"
        raw_ref = base64.b64decode(parts[idx]["inlineData"]["data"])
        with Image.open(io.BytesIO(raw_ref)) as check_ref:
            assert check_ref.format == "PNG"
    assert parts[3] == {"text": "Turn character 45 degrees while preserving outfit colors"}
    assert payload["generationConfig"]["responseModalities"] == ["IMAGE"]

    sidecar = gemini_client.read_sidecar(out)
    assert sidecar["reference_count"] == 3
    assert len(sidecar["reference_hashes"]) == 3
    assert FAKE_AIZA_KEY not in json.dumps(sidecar)


def test_retries_429_and_redacts_secrets_on_failure(monkeypatch):
    png_out = _make_image_bytes(size=(8, 8))
    calls = {"count": 0}
    slept = []

    def flaky_urlopen(req, timeout=0):
        calls["count"] += 1
        if calls["count"] == 1:
            hdrs = Message()
            hdrs["Retry-After"] = "1"
            err_fp = io.BytesIO(f'{{"error":"rate limit for key={FAKE_AQ_KEY}"}}'.encode("utf-8"))
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, err_fp)
        return _FakeHttpResponse({
            "candidates": [{
                "content": {
                    "parts": [{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(png_out).decode("ascii")}}]
                }
            }]
        })

    monkeypatch.setattr(gemini_client.urllib.request, "urlopen", flaky_urlopen)
    data, meta = gemini_client.generate_image_bytes("pixel lamp", sleep=slept.append)
    assert calls["count"] == 2
    assert slept == [1.0]
    assert meta["size"] == [8, 8]
    assert len(data) > 0

    def forbidden_urlopen(req, timeout=0):
        err_fp = io.BytesIO(
            f'{{"error":{{"message":"API key {FAKE_AQ_KEY} and {FAKE_AIZA_KEY} rejected at {req.full_url}"}}}}'.encode("utf-8")
        )
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", Message(), err_fp)

    monkeypatch.setattr(gemini_client.urllib.request, "urlopen", forbidden_urlopen)
    with pytest.raises(gemini_client.GeminiClientError) as caught:
        gemini_client.generate_image_bytes("pixel lamp", sleep=slept.append)
    assert caught.value.status_code == 403
    assert FAKE_AQ_KEY not in str(caught.value)
    assert FAKE_AIZA_KEY not in str(caught.value)
    assert "[redacted]" in str(caught.value)


def test_loads_key_from_dev_vars_file_when_env_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    dev_vars = tmp_path / ".dev.vars"
    dev_vars.write_text(f"OTHER_VAR=1\nGEMINI_API_KEY={FAKE_AQ_KEY}\n", encoding="utf-8")
    monkeypatch.setattr(gemini_client, "KEY_FILES", (dev_vars,))
    assert gemini_client.load_gemini_key() == FAKE_AQ_KEY


@pytest.mark.skipif(os.environ.get("RUN_LIVE_GEMINI_TEST") != "1", reason="Set RUN_LIVE_GEMINI_TEST=1 for live API smoke test")
def test_live_gemini_flash_image_smoke(monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        gemini_client,
        "KEY_FILES",
        (gemini_client.REPO.parent / "SoundBookCF" / ".dev.vars",),
    )
    out = tmp_path / "live.png"
    gemini_client.gemini_t2i("A tiny 16x16 pixel art red apple on solid bright green background", out=out)
    with Image.open(out) as img:
        assert img.width > 0 and img.height > 0
