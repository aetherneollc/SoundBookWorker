"""Unit tests for SiliconFlow TTS adapter (CosyVoice2-0.5B & MOSS-TTSD-v0.5)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import imageio_ffmpeg

from anime_studio.dialogue import _load_chosen_engine
from anime_studio.siliconflow_tts import (
    COSYVOICE2_MODEL,
    MOSS_TTSD_MODEL,
    estimate_cny,
    synthesize_siliconflow,
)


def _fake_wav_bytes() -> bytes:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ff, "-nostdin", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4:sample_rate=24000", "-f", "wav", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=30,
    )
    return proc.stdout


class _FakeResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_estimate_cny_matches_50_per_m_utf8_bytes() -> None:
    text = "我不想让我们最后的回忆，只剩下雨。"
    expected = len(text.encode("utf-8")) * 50.0 / 1_000_000.0
    assert abs(estimate_cny(text) - expected) < 1e-6


def test_synthesize_siliconflow_preset_and_clone_payload(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SILICONFLOW_API_KEY", "sk-test-dummy-key")
    monkeypatch.delenv("MODELHUB_API_KEY", raising=False)
    wav_bytes = _fake_wav_bytes()
    captured: list[dict] = []

    def fake_open(req, timeout=90):
        captured.append({"url": req.full_url, "body": json.loads(req.data.decode("utf-8"))})
        return _FakeResp(wav_bytes)

    ref_wav = tmp_path / "ref.wav"
    ref_wav.write_bytes(wav_bytes)
    spend_p = tmp_path / "sf_spend.json"

    # 1. CosyVoice2 with dynamic ref cloning
    out1 = tmp_path / "out1.wav"
    synthesize_siliconflow(
        "<breath> 你好世界。",
        model=COSYVOICE2_MODEL,
        speaker="lin_xia",
        ref_wav=ref_wav,
        ref_text="参考句",
        out_path=out1,
        spend_path=spend_p,
        urlopen_fn=fake_open,
    )
    assert out1.is_file() and out1.stat().st_size > 1000
    assert captured[0]["url"] == "https://api.siliconflow.cn/v1/audio/speech"
    assert captured[0]["body"]["model"] == COSYVOICE2_MODEL
    assert captured[0]["body"]["input"] == "你好世界。"
    assert captured[0]["body"]["voice"] == ""
    assert captured[0]["body"]["references"][0]["audio"].startswith("data:audio/wav;base64,")

    # 2. MOSS-TTSD with preset voice
    out2 = tmp_path / "out2.wav"
    synthesize_siliconflow(
        "测试。",
        model=MOSS_TTSD_MODEL,
        speaker="lu_chuan",
        out_path=out2,
        spend_path=spend_p,
        urlopen_fn=fake_open,
    )
    assert captured[1]["body"]["voice"] == f"{MOSS_TTSD_MODEL}:benjamin"

    ledger = json.loads(spend_p.read_text(encoding="utf-8"))
    assert len(ledger["calls"]) == 2
    assert ledger["spent_cny"] > 0.0
    assert "sk-test-dummy-key" not in spend_p.read_text(encoding="utf-8")


def test_load_chosen_engine_accepts_siliconflow(tmp_path: Path) -> None:
    for eng in ("siliconflow_cosyvoice", "siliconflow_moss"):
        (tmp_path / "voice_engine.json").write_text(json.dumps({"engine": eng}), encoding="utf-8")
        assert _load_chosen_engine(tmp_path, None) == eng
