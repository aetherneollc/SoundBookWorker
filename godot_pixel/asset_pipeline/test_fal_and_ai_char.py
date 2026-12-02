"""Mocked fal budget, cache, and key checks, plus the 2x2 character postprocess."""

from __future__ import annotations

import io
import json
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import gen_character_ai as gca  # noqa: E402
import pixelize  # noqa: E402
from providers import fal_client  # noqa: E402


SECRET = "unit-test-fal-key-ZZ9"


class _Response:
    def __init__(self, status, payload=None, content=b"", text=None):
        self.status_code = status
        self._payload = payload
        self.content = content
        if text is not None:
            self.text = text
        elif payload is not None:
            self.text = json.dumps(payload)
        else:
            self.text = content.decode("utf-8", "replace")

    def json(self):
        if self._payload is None:
            return json.loads(self.text or "{}")
        return self._payload


def _png(color=(20, 40, 60), size=(8, 8)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, color + (255,)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(fal_client, "KEY_FILES", ())
    monkeypatch.setenv("FAL_KEY", SECRET)
    monkeypatch.setenv("PIXEL_FAL_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("PIXEL_FAL_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("PIXEL_FAL_USD_PER_MP", "1000")
    monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "2")
    monkeypatch.delenv("FAL_KEY_FILE", raising=False)


def test_budget_refuses_before_any_http(monkeypatch):
    monkeypatch.setenv("PIXEL_FAL_USD_PER_MP", "1")
    monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "0.5")

    def boom(*_args, **_kwargs):
        raise AssertionError("network was called")

    monkeypatch.setattr(fal_client.httpx, "request", boom)
    monkeypatch.setattr(fal_client.httpx, "get", boom)
    with pytest.raises(fal_client.BudgetExceededError) as caught:
        fal_client.klein_t2i("a tree", size=(1024, 1024), seed=1, out=Path("unused.png"), tag="m1-test")
    assert SECRET not in str(caught.value)
    assert "0.500000" in str(caught.value)
    assert not fal_client.ledger_path().exists()


def test_budget_counts_existing_ledger_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("PIXEL_FAL_USD_PER_MP", "1")
    monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "1.5")
    fal_client.ledger_path().write_text(json.dumps({
        "version": 1,
        "entries": [{
            "time": "2026-12-02T00:00:00Z",
            "model": "fal-ai/flux-2/klein/4b",
            "tag": "earlier",
            "size": [1024, 1024],
            "megapixels": 1.048576,
            "estimated_cost_usd": 1.0,
            "input_hash": "abc",
            "status": "COMPLETED",
        }],
    }), encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise AssertionError("network was called")

    monkeypatch.setattr(fal_client.httpx, "request", boom)
    with pytest.raises(fal_client.BudgetExceededError):
        fal_client.klein_t2i("a tree", size=(1024, 1024), seed=1, out=tmp_path / "out.png", tag="m1-test")
    book = json.loads(fal_client.ledger_path().read_text(encoding="utf-8"))
    assert len(book["entries"]) == 1
    assert SECRET.encode() not in fal_client.ledger_path().read_bytes()


def test_cache_hit_is_free(monkeypatch, tmp_path):
    png = _png()
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append(method)
        assert SECRET not in url
        assert SECRET not in json.dumps(kwargs.get("json") or kwargs.get("json_body") or {})
        return _Response(200, {"images": [{"url": "https://cdn.example/out.png"}], "seed": 7})

    def fake_get(url, **_kwargs):
        calls.append("GET")
        assert SECRET not in url
        return _Response(200, content=png, text="")

    monkeypatch.setattr(fal_client.httpx, "request", fake_request)
    monkeypatch.setattr(fal_client.httpx, "get", fake_get)
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    fal_client.klein_t2i("same prompt", size=(8, 8), seed=11, out=first, tag="m1-cache")
    paid = json.loads(fal_client.ledger_path().read_text(encoding="utf-8"))
    assert len(paid["entries"]) == 1
    assert paid["entries"][0]["estimated_cost_usd"] == pytest.approx(0.064, abs=1e-6)
    assert paid["entries"][0]["input_hash"]
    assert SECRET.encode() not in fal_client.ledger_path().read_bytes()
    monkeypatch.setenv("PIXEL_FAL_BUDGET_USD", "0")
    fal_client.klein_t2i("same prompt", size=(8, 8), seed=11, out=second, tag="m1-cache")
    assert calls == ["POST", "GET"]
    again = json.loads(fal_client.ledger_path().read_text(encoding="utf-8"))
    assert len(again["entries"]) == 1
    sidecar = json.loads(second.with_suffix(second.suffix + ".json").read_text(encoding="utf-8"))
    assert sidecar["cached"] is True
    assert sidecar["estimated_cost_usd"] == 0
    assert SECRET not in json.dumps(sidecar)
    with Image.open(second) as image:
        assert image.size == (8, 8)


def test_edit_cache_hit_skips_upload(monkeypatch, tmp_path):
    png = _png(color=(9, 9, 9))
    source = tmp_path / "ref.png"
    source.write_bytes(png)
    posts = []
    uploads = []

    def fake_upload(data, key, name):
        uploads.append(name)
        assert SECRET not in name
        assert SECRET not in data.decode("latin1", "replace")
        return "https://cdn.example/ref.png"

    def fake_request(method, url, **kwargs):
        body = kwargs.get("json")
        posts.append(body)
        assert isinstance(body, dict)
        assert body["image_urls"] == ["https://cdn.example/ref.png"]
        assert SECRET not in json.dumps(body)
        return _Response(200, {"images": [{"url": "https://cdn.example/out.png"}], "seed": 3})

    def fake_get(url, **_kwargs):
        return _Response(200, content=png, text="")

    monkeypatch.setattr(fal_client, "_upload", fake_upload)
    monkeypatch.setattr(fal_client.httpx, "request", fake_request)
    monkeypatch.setattr(fal_client.httpx, "get", fake_get)
    fal_client.klein_edit("edit the coat", [source], size=(8, 8), seed=4, out=tmp_path / "a.png", tag="m1-edit")
    fal_client.klein_edit("edit the coat", [source], size=(8, 8), seed=4, out=tmp_path / "b.png", tag="m1-edit")
    assert len(uploads) == 1
    assert len(posts) == 1
    book = json.loads(fal_client.ledger_path().read_text(encoding="utf-8"))
    assert len(book["entries"]) == 1
    assert SECRET.encode() not in fal_client.ledger_path().read_bytes()


def test_http_error_redacts_the_key(monkeypatch, tmp_path):
    def fake_request(_method, _url, **_kwargs):
        return _Response(401, text="denied " + SECRET + " Authorization: Key " + SECRET)

    monkeypatch.setattr(fal_client.httpx, "request", fake_request)
    with pytest.raises(fal_client.FalClientError) as caught:
        fal_client.klein_t2i("a tree", size=(8, 8), seed=2, out=tmp_path / "nope.png", tag="m1-auth")
    assert caught.value.status_code == 401
    assert SECRET not in str(caught.value)
    assert "401" in str(caught.value)
    assert caught.value.__cause__ is None
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes()


def test_key_file_loader_does_not_touch_repo_env(monkeypatch, tmp_path):
    secret = "file-only-fal-key-QQ7"
    env_file = tmp_path / "local.env"
    env_file.write_text("FAL_KEY=" + secret + "\n", encoding="utf-8")
    monkeypatch.delenv("FAL_KEY", raising=False)
    monkeypatch.setenv("FAL_KEY_FILE", str(env_file))
    monkeypatch.setattr(fal_client, "KEY_FILES", ())
    assert fal_client.load_fal_key() == secret


def _cross_board() -> Image.Image:
    board = np.zeros((128, 128, 4), dtype=np.uint8)
    board[..., 1] = 255
    board[..., 3] = 255
    board[60:68, :, :3] = 0
    board[:, 60:68, :3] = 0
    rectangles = (
        (4, 40, 10, 26, (220, 40, 40, 255)),
        (18, 54, 80, 96, (40, 80, 220, 255)),
        (76, 112, 12, 28, (220, 200, 40, 255)),
        (96, 132, 88, 104, (240, 240, 240, 255)),
    )
    for top, bottom, left, right, color in rectangles:
        bottom = min(bottom, 128)
        right = min(right, 128)
        board[top:bottom, left:right] = color
    board[60:68, :, :3] = 0
    board[:, 60:68, :3] = 0
    return Image.fromarray(board, "RGBA")


def test_split_removes_cross_green_and_pins_feet():
    board = _cross_board()
    cells = gca.split_board(board)
    assert len(cells) == 4
    for cell in cells:
        assert 50 <= cell.width < 70
        assert 50 <= cell.height < 70
        arr = np.array(cell)
        black = np.all(arr[:, :, :3] <= 5, axis=2)
        assert not black.all(axis=0).any()
        assert not black.all(axis=1).any()
        subject = gca.extract_subject(cell)
        opaque = np.array(subject)
        visible = opaque[..., 3] == 255
        assert visible.any()
        green = (opaque[..., 1] > 200) & (opaque[..., 0] < 80) & (opaque[..., 2] < 80) & visible
        assert not green.any()
        assert set(np.unique(opaque[..., 3])).issubset({0, 255})
    drifts = [gca.panel_foot_drift(cell) for cell in cells]
    assert max(drifts) > 5
    packed = gca.frames_from_board(board, palette="night")
    assert len(packed["frames"]) == 4
    assert packed["metrics"]["foot_drift_after_px"] == 0
    assert packed["metrics"]["foot_drift_before_px"] > 5
    assert packed["metrics"]["color_deviation"] > 0
    assert packed["metrics"]["iou"] is not None
    for frame in packed["frames"]:
        assert frame.size == (48, 64)
        arr = np.array(frame)
        assert set(np.unique(arr[..., 3])).issubset({0, 255})
        assert int(np.where(arr[..., 3] == 255)[0].max()) == 60
        assert gca.frame_height(frame) == 54


def test_template_baseline_is_on_the_contract_anchor():
    palette = pixelize.load_palette("night")
    frames = gca.synthesize_template_character(palette)
    assert set(gca.ACTION_FRAMES) <= set(frames)
    for action, count in gca.ACTION_FRAMES.items():
        assert len(frames[action]) == count
        heights = []
        for frame in frames[action]:
            assert frame.size == (48, 64)
            assert gca.frame_foot_drift(frame) == 0
            point = gca.frame_foot_point(frame)
            assert point is not None and point[0] == 24
            assert gca.color_deviation(frame, palette) == 0
            alpha = set(np.unique(np.array(frame)[..., 3]))
            assert alpha.issubset({0, 255})
            heights.append(gca.frame_height(frame))
        if action != "sit":
            assert max(heights) - min(heights) <= 1
            assert all(52 <= height <= 56 for height in heights)
        else:
            assert heights[0] >= 40


def test_default_budget_is_two_dollars(monkeypatch):
    monkeypatch.delenv("PIXEL_FAL_BUDGET_USD", raising=False)
    assert fal_client.budget_limit() == Decimal("2.0")


def test_build_character_from_board_pins_feet(tmp_path):
    board = _cross_board()
    packed = gca.build_character_from_boards(
        {"idle": board}, tmp_path / "ai", name="林岚", palette="character",
    )
    document = packed["character"]
    assert document["cell"] == [48, 64]
    assert document["foot"] == [24, 60]
    assert (tmp_path / "ai" / "sheet.png").is_file()
    assert (tmp_path / "ai" / "source.json").is_file()
    assert packed["metrics"]["idle"]["foot_drift_after_px"] == 0
    assert packed["metrics"]["idle"]["foot_drift_before_px"] > 5
    for frame in packed["frames"]["idle"]:
        assert frame.size == (48, 64)
        assert int(np.where(np.array(frame)[..., 3] == 255)[0].max()) == 60


def test_route_b_gen_character_qc(tmp_path):
    import gen_character as gc
    from qc_pixels import qc_character

    dest = tmp_path / "lin"
    document = gc.build_character(dict(gca.PERSONA), dest, name="林岚")
    assert set(gca.REQUIRED_ACTIONS) <= set(document["actions"])
    assert set(gca.OPTIONAL_ACTIONS) <= set(document["actions"])
    report = qc_character(dest)
    assert report["ok"], report["issues"]
    assert report["metrics"]["foot_drift_px"] == 0
    assert report["metrics"]["off_palette"] == 0
    assert report["metrics"]["semi_transparent"] == 0
    assert 52 <= report["metrics"]["measured_height_px"] <= 56
