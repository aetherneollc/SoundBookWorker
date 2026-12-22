"""Meiyin / Siren: a warmer female narrator, and a real Edge wav in each language.

Mapping and prosody tests stay offline. The live test calls ``voice_lines.speak(..., engine="edge")``
and checks the wav Edge actually wrote.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent
WORKER = ROOT.parent
for entry in (str(WORKER), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import voice_lines
from renderer.synthesize import resolve_edge_voice, sultry_prosody, synthesize, write_edge_mp3

ZH_LINE = "雨夜，三点十七分。街角便利店的灯还亮着。"
EN_LINE = "Three seventeen. The corner store is still lit, and the street is empty."
JA_LINE = "雨の夜、三時十七分。角の店の灯はまだついている。"
KO_LINE = "비 오는 밤, 세 시 십칠 분. 모퉁이 가게 불은 아직 켜져 있다."


def test_meiyin_and_siren_map_without_moving_the_older_personas():
    cases = {
        ("Meiyin", "zh", "旁白"): "zh-CN-XiaoxiaoNeural",
        ("meiyin", "zh", ""): "zh-CN-XiaoxiaoNeural",
        ("魅音", "zh", ""): "zh-CN-XiaoxiaoNeural",
        ("siren", "zh", ""): "zh-CN-XiaoxiaoNeural",
        ("Siren", "zh", ""): "zh-CN-XiaoxiaoNeural",
        ("性感女声", "zh", ""): "zh-CN-XiaoxiaoNeural",
        ("Siren", "en", ""): "en-US-AvaMultilingualNeural",
        ("Meiyin", "en", ""): "en-US-AvaMultilingualNeural",
        ("Meiyin", "ja", ""): "ja-JP-NanamiNeural",
        ("Siren", "ja", ""): "ja-JP-NanamiNeural",
        ("Meiyin", "ko", ""): "ko-KR-SunHiNeural",
        ("Xiaoyu", "ko", ""): "ko-KR-SunHiNeural",
        ("Junhao", "ko", ""): "ko-KR-InJoonNeural",
        ("Zhiming", "ko", ""): "ko-KR-InJoonNeural",
        ("Junhao", "ja", ""): "ja-JP-KeitaNeural",
        ("Zhiming", "ja", ""): "ja-JP-KeitaNeural",
        ("Weiguo", "ja", ""): "ja-JP-KeitaNeural",
        ("Mortis", "ja", ""): "ja-JP-KeitaNeural",
        ("Saki", "ja", ""): "ja-JP-NanamiNeural",
        ("Xiaoyu", "zh", "林岚"): "zh-CN-XiaoxiaoNeural",
        ("Weiguo", "zh", "旁白"): "zh-CN-YunyangNeural",
        ("Junhao", "zh", "陈工"): "zh-CN-YunxiNeural",
        ("Nathan", "en", ""): "en-US-AndrewMultilingualNeural",
        ("Ava", "en", ""): "en-US-AvaMultilingualNeural",
    }
    for (voice, language, speaker), expected in cases.items():
        assert resolve_edge_voice(voice, language, speaker) == expected, voice
    listed = {"en-US-AvaMultilingualNeural", "en-US-AndrewMultilingualNeural"}
    assert resolve_edge_voice("Siren", "en", "", listed) == "en-US-AvaMultilingualNeural"
    assert resolve_edge_voice("Siren", "en", "", set()) == "en-US-AriaNeural"
    assert resolve_edge_voice("Ava", "en", "", set()) == "en-US-AriaNeural"


def test_sultry_prosody_is_slower_and_lower_and_other_voices_have_none():
    assert sultry_prosody("Meiyin", "zh") == ("-6%", "-4Hz")
    assert sultry_prosody("魅音", "zh") == ("-6%", "-4Hz")
    assert sultry_prosody("Siren", "en") == ("-5%", "-3Hz")
    assert sultry_prosody("Meiyin", "en") == ("-5%", "-3Hz")
    assert sultry_prosody("Meiyin", "ja") == ("-5%", "-3Hz")
    assert sultry_prosody("性感女声", "ko") == ("-5%", "-3Hz")
    assert sultry_prosody("Xiaoyu", "zh") is None
    assert sultry_prosody("Weiguo", "zh") is None
    assert sultry_prosody("Junhao", "ko") is None
    assert sultry_prosody("Nathan", "en") is None


def test_default_narrator_is_meiyin_and_a_silent_line_keeps_that_name():
    assert voice_lines.DEFAULT_VOICE == {"zh": "Meiyin", "en": "Siren", "ja": "Meiyin", "ko": "Meiyin"}
    lines = [{"text": ZH_LINE}]
    assert voice_lines.speak(lines, language="zh", engine="none") == "none"
    assert lines[0]["voice"] == "Meiyin"
    assert lines[0]["seconds"] >= 0.9
    assert "file" not in lines[0]


def test_none_stays_none_and_missing_moss_can_still_be_forced_silent(monkeypatch):
    """test_screenplay.py passes engine none. That path must not grow a network call."""
    monkeypatch.setattr(voice_lines, "_moss_repo", lambda: None)
    monkeypatch.setenv("SOUNDBOOK_OFFLINE_VOICE", "1")
    monkeypatch.delenv("PIXEL_VOICE_FALLBACK", raising=False)
    assert voice_lines.resolve_speak_engine("none") == "none"
    assert voice_lines.resolve_speak_engine("edge") == "edge"
    assert voice_lines.resolve_speak_engine("moss") == "none"

    monkeypatch.delenv("SOUNDBOOK_OFFLINE_VOICE", raising=False)
    monkeypatch.setenv("PIXEL_VOICE_FALLBACK", "none")
    assert voice_lines.resolve_speak_engine("moss") == "none"

    monkeypatch.delenv("PIXEL_VOICE_FALLBACK", raising=False)
    monkeypatch.setattr(voice_lines, "_edge_tts_importable", lambda: True)
    assert voice_lines.resolve_speak_engine("moss") == "none"

    monkeypatch.setattr(voice_lines, "_edge_tts_importable", lambda: False)
    assert voice_lines.resolve_speak_engine("moss") == "none"


def _render(monkeypatch, tmp_path: Path, language: str, tracks: list[dict], catalog):
    tmp_path.mkdir(parents=True, exist_ok=True)
    calls = []

    def fake_write(text, voice, rate, destination, *args, **kwargs):
        calls.append({"text": text, "voice": voice, "rate": rate, "pitch": kwargs.get("pitch"), "extra": args})
        destination.write_bytes(b"ID3" + bytes(220))
        return [], None

    def fake_convert(source, destination, speaker=""):
        destination.write_bytes(b"R" * 4096)

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "tts_engine": "edge", "language": language, "audio_tracks": tracks,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SOUNDBOOK_TTS_ENGINE", raising=False)
    with mock.patch("renderer.synthesize.write_edge_mp3", side_effect=fake_write), \
            mock.patch("renderer.synthesize.convert_speech_wav", side_effect=fake_convert), \
            mock.patch("renderer.synthesize.edge_voice_names", return_value=catalog):
        synthesize(manifest)
    return calls


def test_xiaoyu_stays_brisk_and_meiyin_drops_rate_and_pitch(monkeypatch, tmp_path):
    calls = _render(monkeypatch, tmp_path, "zh", [
        {"tts_text": "准备出发。", "tts_voice": "Xiaoyu", "speaker": "林岚"},
        {"tts_text": "雨夜，三点十七分。", "tts_voice": "Meiyin", "speaker": "旁白"},
    ], catalog=None)
    assert calls[0] == {"text": "准备出发。", "voice": "zh-CN-XiaoxiaoNeural", "rate": "+12%", "pitch": None, "extra": ()}
    assert calls[1]["voice"] == "zh-CN-XiaoxiaoNeural"
    assert calls[1]["rate"] == "-6%"
    assert calls[1]["pitch"] == "-4Hz"
    assert calls[1]["extra"] == ()


def test_siren_japanese_and_korean_use_their_sultry_prosody(monkeypatch, tmp_path):
    english = _render(monkeypatch, tmp_path / "en", "en", [
        {"tts_text": "Good night.", "tts_voice": "Siren"},
    ], catalog={"en-US-AvaMultilingualNeural", "en-US-AriaNeural", "en-US-AvaNeural"})
    assert english[0]["voice"] == "en-US-AvaMultilingualNeural"
    assert english[0]["rate"] == "-5%"
    assert english[0]["pitch"] == "-3Hz"

    japanese = _render(monkeypatch, tmp_path / "ja", "ja", [
        {"tts_text": JA_LINE, "tts_voice": "Meiyin"},
        {"tts_text": "行く。", "tts_voice": "Junhao"},
    ], catalog=None)
    assert japanese[0]["voice"] == "ja-JP-NanamiNeural"
    assert japanese[0]["rate"] == "-5%"
    assert japanese[0]["pitch"] == "-3Hz"
    assert japanese[1]["voice"] == "ja-JP-KeitaNeural"
    assert japanese[1]["rate"] == "+8%"
    assert japanese[1]["pitch"] is None

    korean = _render(monkeypatch, tmp_path / "ko", "ko", [
        {"tts_text": KO_LINE, "tts_voice": "Meiyin"},
        {"tts_text": "가자.", "tts_voice": "Zhiming"},
    ], catalog=None)
    assert korean[0]["voice"] == "ko-KR-SunHiNeural"
    assert korean[0]["rate"] == "-5%"
    assert korean[0]["pitch"] == "-3Hz"
    assert korean[1]["voice"] == "ko-KR-InJoonNeural"
    assert korean[1]["pitch"] is None


def test_communicate_omits_pitch_unless_the_line_asks_for_it(tmp_path):
    """The mocked Communicate in test_synthesize.py does not accept a pitch argument."""

    class Plain:
        def __init__(self, text, voice, rate="+0%", boundary="SentenceBoundary"):
            self.boundary = boundary

        async def stream(self):
            if self.boundary != "WordBoundary":
                raise AssertionError(self.boundary)
            yield {"type": "audio", "data": b"ID3" + bytes(180)}

        async def save(self, path):
            raise AssertionError(path)

    class Pitched:
        def __init__(self, text, voice, rate="+0%", boundary="SentenceBoundary", pitch="+0Hz"):
            self.seen = (voice, rate, pitch, boundary)

        async def stream(self):
            yield {"type": "audio", "data": b"ID3" + bytes(180)}

        async def save(self, path):
            raise AssertionError(path)

    plain = mock.Mock()
    plain.Communicate = Plain
    holder = {}

    class Recording(Pitched):
        def __init__(self, text, voice, rate="+0%", boundary="SentenceBoundary", pitch="+0Hz"):
            super().__init__(text, voice, rate, boundary, pitch)
            holder["seen"] = self.seen

    pitched = mock.Mock()
    pitched.Communicate = Recording
    destination = tmp_path / "plain.mp3"
    with mock.patch.dict(sys.modules, {"edge_tts": plain}):
        words, _duration = write_edge_mp3("准备出发。", "zh-CN-XiaoxiaoNeural", "+12%", destination)
    assert words == []
    assert destination.stat().st_size >= 128

    sultry = tmp_path / "sultry.mp3"
    with mock.patch.dict(sys.modules, {"edge_tts": pitched}):
        write_edge_mp3("雨夜。", "zh-CN-XiaoxiaoNeural", "-6%", sultry, pitch="-4Hz")
    assert holder["seen"] == ("zh-CN-XiaoxiaoNeural", "-6%", "-4Hz", "WordBoundary")


def _wav_report(path: Path) -> dict:
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        frames = handle.getnframes()
    seconds = frames / float(rate)
    info = {
        "path": str(path),
        "bytes": path.stat().st_size,
        "rate": rate,
        "channels": channels,
        "width": width,
        "seconds": round(seconds, 3),
        "format": f"pcm_s{width * 8}le",
    }
    print(
        f"NARRATOR wav {path.name}: {info['seconds']}s {info['rate']}Hz "
        f"{info['channels']}ch {info['format']} {info['bytes']} bytes"
    )
    return info


@pytest.mark.parametrize(
    ("language", "voice", "text"),
    [
        ("zh", "Meiyin", ZH_LINE),
        ("en", "Siren", EN_LINE),
        ("ja", "Meiyin", JA_LINE),
        ("ko", "Meiyin", KO_LINE),
    ],
)
def test_live_edge_narrator_writes_a_real_wav(language, voice, text, monkeypatch):
    monkeypatch.delenv("SOUNDBOOK_OFFLINE_VOICE", raising=False)
    monkeypatch.delenv("PIXEL_VOICE_FALLBACK", raising=False)
    monkeypatch.setenv("SOUNDBOOK_TTS_ENGINE", "edge")
    lines = [{"text": text, "voice": voice}]
    used = voice_lines.speak(lines, language=language, engine="edge")
    assert used == "edge", used
    path = Path(lines[0]["file"])
    info = _wav_report(path)
    assert info["bytes"] > 10 * 1024, info
    assert info["rate"] == 24000, info
    assert info["channels"] == 1, info
    assert info["width"] == 2, info
    assert info["seconds"] > 1.0, info
    assert abs(lines[0]["seconds"] - info["seconds"]) < 0.05
