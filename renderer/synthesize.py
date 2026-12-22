#!/usr/bin/env python3
"""Generate an episode's speech on the Actions runner.

``tts_engine`` selects the backend:

* ``edge`` — Microsoft neural voices via ``edge-tts`` (clear Chinese, no model weights)
* ``moss`` — MOSS-TTS-Nano, kept for episodes that already pin that engine

Set ``SOUNDBOOK_TTS_ENGINE=edge`` or ``moss`` to override the manifest locally or in CI.

Edge lines also get a ``<wav-stem>.words.json`` sidecar. ``Communicate.stream()``
is asked for ``WordBoundary`` events; when those events are missing the sidecar
still gets a token-weight estimate. A timing failure never blocks the wav.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


DEFAULT_VOICE = {"zh": "Meiyin", "en": "Siren", "ja": "Meiyin", "ko": "Meiyin"}
MIN_WAV_BYTES = 4096
EDGE_ATTEMPTS = 3
EDGE_PACE_SECONDS = 0.28
_LAST_EDGE_REQUEST_AT = 0.0

_EDGE_TRANSIENT_DROP_MARKERS = (
    "connectionclosedbeforeaudio",
    "closed the connection before sending any audio",
    "close code 1006",
    "websocketerror",
    "unexpectedresponse",
    "skewadjustmenterror",
)

_EDGE_FALLBACK_CHAIN: dict[str, tuple[str, ...]] = {
    "en-US-AndrewMultilingualNeural": ("en-US-AndrewNeural", "en-US-GuyNeural", "en-US-ChristopherNeural"),
    "en-US-AvaMultilingualNeural": ("en-US-AriaNeural", "en-US-AvaNeural", "en-US-JennyNeural"),
    "en-US-AndrewNeural": ("en-US-GuyNeural", "en-US-ChristopherNeural"),
    "en-US-AriaNeural": ("en-US-JennyNeural", "en-US-AvaNeural"),
    "en-US-BrianNeural": ("en-US-GuyNeural", "en-US-AndrewNeural"),
    "en-US-JennyNeural": ("en-US-AriaNeural", "en-US-AvaNeural"),
    "zh-CN-XiaoxiaoNeural": ("zh-CN-XiaoyiNeural", "zh-CN-XiaochenNeural", "zh-CN-YunxiNeural"),
    "zh-CN-XiaoyiNeural": ("zh-CN-XiaoxiaoNeural", "zh-CN-XiaochenNeural"),
    "zh-CN-XiaochenNeural": ("zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"),
    "zh-CN-YunxiNeural": ("zh-CN-YunyangNeural", "zh-CN-YunjianNeural"),
    "zh-CN-YunyangNeural": ("zh-CN-YunxiNeural", "zh-CN-YunjianNeural"),
    "zh-CN-YunjianNeural": ("zh-CN-YunyangNeural", "zh-CN-YunxiNeural"),
    "ja-JP-NanamiNeural": ("ja-JP-KeitaNeural",),
    "ja-JP-KeitaNeural": ("ja-JP-NanamiNeural",),
    "ko-KR-SunHiNeural": ("ko-KR-InJoonNeural",),
    "ko-KR-InJoonNeural": ("ko-KR-SunHiNeural",),
}

_ZH_DIGITS = "零一二三四五六七八九"
_STAGE_DIRECTION_RE = re.compile(
    r"（[^）]{0,80}）|\([^)\n]{0,80}\)|【[^】]{0,80}】|\[[^\]\n]{0,80}\]"
)
_CONTROL_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u200b-\u200f\ufeff]")
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,8})-(\d{1,4})(?![A-Za-z0-9])")
_TEMPERATURE_RE = re.compile(r"(?<![A-Za-z0-9.])(-?\d+(?:\.\d+)?)\s*(?:℃|°C)")
_PERCENT_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[%％]")
_DECIMAL_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+\.\d+)(?![A-Za-z0-9.])")

_ZH_EDGE = {
    "xiaoyu": "zh-CN-XiaoxiaoNeural",
    "longxiaochun": "zh-CN-XiaoxiaoNeural",
    "女性主声线": "zh-CN-XiaoxiaoNeural",
    "林岚": "zh-CN-XiaoxiaoNeural",
    "junhao": "zh-CN-YunxiNeural",
    "longcheng": "zh-CN-YunxiNeural",
    "男性主声线": "zh-CN-YunxiNeural",
    "陈工": "zh-CN-YunxiNeural",
    "weiguo": "zh-CN-YunyangNeural",
    "longhua": "zh-CN-YunyangNeural",
    "旁白": "zh-CN-YunyangNeural",
    "片头": "zh-CN-YunyangNeural",
    "zhiming": "zh-CN-YunjianNeural",
    "longshu": "zh-CN-YunjianNeural",
    "阿拓": "zh-CN-YunjianNeural",
    "at1": "zh-CN-YunjianNeural",
    "at-1": "zh-CN-YunjianNeural",
    "robot": "zh-CN-YunjianNeural",
    "yuewen": "zh-CN-XiaoyiNeural",
    "longanyang": "zh-CN-XiaoyiNeural",
    "lingyu": "zh-CN-XiaochenNeural",
}
_EN_EDGE = {
    "nathan": "en-US-AndrewMultilingualNeural",
    "adam": "en-US-BrianNeural",
    "ava": "en-US-AvaMultilingualNeural",
    "bella": "en-US-JennyNeural",
}
# Classic neural voices used when the multilingual short names are not installed.
_MULTILINGUAL_FALLBACK = {
    "en-US-AndrewMultilingualNeural": "en-US-AndrewNeural",
    "en-US-AvaMultilingualNeural": "en-US-AriaNeural",
}
_EDGE_TICKS_PER_SECOND = 10_000_000
_TIMING_TOKEN = re.compile(
    r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)?|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]|[^\s]"
)
# Late-night narrator. Aliases share one persona; the neural voice still depends on language.
_SULTRY_KEYS = {"meiyin", "siren", "魅音", "性感女声"}
_SULTRY_NEURAL = {
    "zh": "zh-CN-XiaoxiaoNeural",
    "en": "en-US-AvaMultilingualNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
}
# Slower and a little lower than the newsreader defaults, so Xiaoxiao reads as velvet, not briefing.
_SULTRY_RATE = {"zh": "-6%", "en": "-5%", "ja": "-5%", "ko": "-5%"}
_SULTRY_PITCH = {"zh": "-4Hz", "en": "-3Hz", "ja": "-3Hz", "ko": "-3Hz"}
_JA_FEMALE = {
    "saki": "ja-JP-NanamiNeural",
    "soyo": "ja-JP-NanamiNeural",
    "xiaoyu": "ja-JP-NanamiNeural",
    "yuewen": "ja-JP-NanamiNeural",
    "lingyu": "ja-JP-NanamiNeural",
    "ava": "ja-JP-NanamiNeural",
    "bella": "ja-JP-NanamiNeural",
    "meiyin": "ja-JP-NanamiNeural",
    "siren": "ja-JP-NanamiNeural",
    "魅音": "ja-JP-NanamiNeural",
    "性感女声": "ja-JP-NanamiNeural",
}
# ja-JP-KeitaNeural is the only male Japanese neural voice in edge_tts.list_voices().
_JA_MALE = {
    "junhao": "ja-JP-KeitaNeural",
    "zhiming": "ja-JP-KeitaNeural",
    "weiguo": "ja-JP-KeitaNeural",
    "nathan": "ja-JP-KeitaNeural",
    "adam": "ja-JP-KeitaNeural",
    "mortis": "ja-JP-KeitaNeural",
    "umiri": "ja-JP-KeitaNeural",
}
_KO_FEMALE = {
    "xiaoyu", "yuewen", "lingyu", "longxiaochun", "longanyang", "林岚",
    "meiyin", "siren", "魅音", "性感女声",
}
_CROSS_EDGE = {**_ZH_EDGE, **_EN_EDGE, **_JA_FEMALE}


def speech_cache_id(language: str, voice: str, text: str) -> str:
    """Stable cache identity for one utterance; changes in text or voice miss safely."""
    return hashlib.sha256(f"{language}\0{voice}\0{text.strip()}".encode("utf-8")).hexdigest()[:20]


def ffmpeg_bin() -> str:
    """ffmpeg on PATH, otherwise the binary shipped with imageio-ffmpeg."""
    try:
        from renderer.mux import ffmpeg_executable
    except ImportError:
        from mux import ffmpeg_executable
    return ffmpeg_executable()


def _zh_int(value: int) -> str:
    if value < 0:
        return "负" + _zh_int(-value)
    if value == 0:
        return "零"
    if value < 10:
        return _ZH_DIGITS[value]
    if value < 20:
        return "十" + (_ZH_DIGITS[value % 10] if value % 10 else "")
    if value < 100:
        tens, ones = divmod(value, 10)
        return _ZH_DIGITS[tens] + "十" + (_ZH_DIGITS[ones] if ones else "")
    if value < 1000:
        hundreds, rest = divmod(value, 100)
        head = _ZH_DIGITS[hundreds] + "百"
        if rest == 0:
            return head
        if rest < 10:
            return head + "零" + _ZH_DIGITS[rest]
        if rest < 20:
            return head + "一" + _zh_int(rest)
        return head + _zh_int(rest)
    return str(value)


def _zh_number(token: str) -> str:
    negative = token.startswith("-")
    body = token[1:] if negative else token
    if "." in body:
        whole, frac = body.split(".", 1)
        whole_read = "零" if int(whole or "0") == 0 else _zh_int(int(whole))
        frac_read = "".join(_ZH_DIGITS[int(char)] for char in frac if char.isdigit())
        read = f"{whole_read}点{frac_read}"
    else:
        read = _zh_int(int(body))
    return ("零下" + read) if negative else read


def _spell_letters(token: str) -> str:
    return " ".join(char for char in token.upper())


def normalize_tts_text(text: str, language: str) -> str:
    """Make a line safe to read aloud.

    Stage directions such as ``（轻笑）`` or ``[停顿]`` are dropped. Designators
    and units (``AT-1``, ``15%``, ``0.5``, ``℃``) are rewritten so a neural
    voice does not skip, split, or invent syllables. Extra whitespace and
    control characters are removed.
    """
    cleaned = _CONTROL_RE.sub("", str(text or ""))
    cleaned = _STAGE_DIRECTION_RE.sub(" ", cleaned)
    lang = (language or "zh").split("-")[0].lower()

    def code(match: re.Match[str]) -> str:
        letters = _spell_letters(match.group(1))
        number = match.group(2)
        if lang == "zh":
            return f"{letters} {_zh_int(int(number))}号"
        return f"{letters} {number}"

    def temperature(match: re.Match[str]) -> str:
        token = match.group(1)
        if lang == "zh":
            return f"{_zh_number(token)}摄氏度"
        if lang == "en":
            return f"{token} degrees Celsius"
        return f"{token} °C"

    def percent(match: re.Match[str]) -> str:
        token = match.group(1)
        if lang == "zh":
            return f"百分之{_zh_number(token)}"
        if lang == "en":
            return f"{token} percent"
        return f"{token}%"

    def decimal(match: re.Match[str]) -> str:
        if lang != "zh":
            return match.group(0)
        return _zh_number(match.group(1))

    cleaned = _TEMPERATURE_RE.sub(temperature, cleaned)
    cleaned = _PERCENT_RE.sub(percent, cleaned)
    cleaned = _DECIMAL_RE.sub(decimal, cleaned)
    cleaned = _CODE_RE.sub(code, cleaned)
    if lang == "zh":
        cleaned = cleaned.replace("℃", "摄氏度").replace("%", "百分之").replace("％", "百分之")
    elif lang == "en":
        cleaned = cleaned.replace("℃", " degrees Celsius ").replace("%", " percent ").replace("％", " percent ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _voice_key(voice: str) -> str:
    return re.sub(r"[\s_]+", "", (voice or "").strip().lower())


def _lookup_voice(table: dict[str, str], voice: str) -> str | None:
    raw = (voice or "").strip()
    if not raw:
        return None
    if raw in table:
        return table[raw]
    key = _voice_key(raw)
    if key in table:
        return table[key]
    hyphenless = key.replace("-", "")
    return table.get(hyphenless)


def _is_sultry(voice: str) -> bool:
    """True for the Meiyin / Siren late-night narrator and its written aliases."""
    raw = (voice or "").strip()
    if raw in {"魅音", "性感女声"}:
        return True
    return _voice_key(raw) in _SULTRY_KEYS


def sultry_prosody(voice: str, language: str) -> tuple[str, str] | None:
    """Custom ``(rate, pitch)`` for Meiyin / Siren, or None so other personas stay on the language rate.

    Xiaoyu and Weiguo must keep the plain language rate. Their unit tests call
    ``Communicate`` without a pitch argument.
    """
    if not _is_sultry(voice):
        return None
    lang = (language or "zh").split("-")[0].lower()
    if lang not in _SULTRY_NEURAL:
        lang = "zh"
    return _SULTRY_RATE[lang], _SULTRY_PITCH[lang]


def _uses_custom_pitch(pitch: str | None) -> bool:
    """True when pitch would change the voice. ``+0Hz`` is Edge's own default and must be omitted."""
    token = (pitch or "").strip().lower()
    return bool(token) and token not in {"+0hz", "0hz", "default"}


def _open_edge_communicate(text: str, voice: str, rate: str, pitch: str | None = None, **extra):
    """Build ``Communicate`` and pass ``pitch`` only for a non-default sultry delivery."""
    import edge_tts

    kwargs: dict = {"rate": rate}
    if extra:
        kwargs.update(extra)
    if _uses_custom_pitch(pitch):
        kwargs["pitch"] = pitch
    return edge_tts.Communicate(text, voice, **kwargs)


def prefers_multilingual_alias(voice: str, language: str = "") -> bool:
    """True when this request may resolve to Andrew/Ava Multilingual."""
    requested = (voice or "").strip()
    if requested in _MULTILINGUAL_FALLBACK:
        return True
    if re.search(r"Neural$", requested):
        return False
    # Nathan/Ava are multilingual aliases in every language slot.
    if _voice_key(requested) in {"nathan", "ava"}:
        return True
    # English Meiyin / Siren resolves to Ava Multilingual, then Aria or Ava.
    lang = (language or "").split("-")[0].lower()
    return lang == "en" and _is_sultry(requested)


def degrade_unsupported_voice(voice: str, available: set[str] | None) -> str:
    """Keep a multilingual voice when the catalog is unknown or lists it.

    ``available is None`` means the catalog was not loaded. An empty catalog
    or a catalog that omits the multilingual short name drops to the classic
    neural voice so synthesis still has a free Edge voice to call.
    """
    fallback = _MULTILINGUAL_FALLBACK.get(voice)
    if not fallback or available is None or voice in available:
        return voice
    return fallback


def edge_voice_names() -> set[str] | None:
    """Short names from ``edge_tts.list_voices()``, or None when the catalog is unreachable."""
    try:
        import edge_tts
    except ImportError:
        return None
    try:
        rows = asyncio.run(edge_tts.list_voices())
    except Exception:
        return None
    names: set[str] = set()
    for row in rows or []:
        if isinstance(row, dict):
            short = str(row.get("ShortName") or row.get("Name") or "").strip()
        else:
            short = str(getattr(row, "short_name", "") or row).strip()
        if short:
            names.add(short)
    return names


def resolve_edge_voice(
    voice: str,
    language: str,
    speaker: str = "",
    available: set[str] | None = None,
) -> str:
    """Map a MOSS name, Aliyun name, character name, or Edge name to an Edge voice."""
    return degrade_unsupported_voice(_map_edge_voice(voice, language, speaker), available)


def _map_edge_voice(voice: str, language: str, speaker: str = "") -> str:
    """Map a MOSS name, Aliyun name, character name, or Edge name to an Edge voice."""
    requested = (voice or "").strip()
    if re.search(r"Neural$", requested):
        return requested
    lang = (language or "zh").split("-")[0].lower()
    speaker_blob = f"{speaker or ''} {requested}"
    if lang == "zh" and re.search(r"阿拓|AT-1|robot", speaker_blob, re.IGNORECASE):
        mapped = _lookup_voice(_ZH_EDGE, requested)
        robot_aliases = {"", "zhiming", "longshu", "阿拓", "at1", "at-1", "robot", "weiguo", "旁白"}
        if mapped is None or _voice_key(requested) in robot_aliases or requested in {"阿拓", "旁白"}:
            return "zh-CN-YunjianNeural"
        return mapped
    if _is_sultry(requested):
        return _SULTRY_NEURAL.get(lang, _SULTRY_NEURAL["zh"])
    tables = {"zh": _ZH_EDGE, "en": _EN_EDGE, "ja": _JA_FEMALE}
    mapped = _lookup_voice(tables.get(lang, {}), requested)
    if mapped:
        return mapped
    if lang == "ja":
        male = _lookup_voice(_JA_MALE, requested)
        if male:
            return male
        # Any other named speaker is male. An empty request stays on Nanami, the ja default.
        return "ja-JP-KeitaNeural" if requested else "ja-JP-NanamiNeural"
    if lang == "ko":
        key = _voice_key(requested)
        # ko-KR-InJoonNeural is the male voice; SunHi is the female voice. Both are in list_voices().
        if requested in _KO_FEMALE or key in _KO_FEMALE or re.search(r"女|female|林岚", speaker_blob, re.IGNORECASE):
            return "ko-KR-SunHiNeural"
        return "ko-KR-InJoonNeural"
    mapped = _lookup_voice(_CROSS_EDGE, requested)
    if mapped:
        return mapped
    defaults = {
        "zh": "zh-CN-YunyangNeural",
        "en": "en-US-AndrewNeural",
        "ja": "ja-JP-NanamiNeural",
        "ko": "ko-KR-InJoonNeural",
    }
    return defaults.get(lang, "zh-CN-YunyangNeural")


def edge_rate(language: str) -> str:
    """Match the old short-video pacing without a second atempo pass."""
    return {"en": "+14%", "zh": "+12%", "ja": "+8%", "ko": "+8%"}.get(
        (language or "").split("-")[0].lower(), "+0%"
    )


def edge_audio_filter(speaker: str) -> str:
    """Trim only the outer silence and level the line.

    Silence is removed from the start, then the clip is reversed and the
    same trim is applied to the other end. ``stop_periods`` in one pass
    treats pauses inside a sentence as removable silence and cuts words.

    A robot speaker gets a gentle high-pass plus a small presence peak.
    That is a light band emphasis, not a hard bandpass: a hard bandpass
    muffles consonants and makes the line unintelligible.
    """
    parts: list[str] = []
    if re.search(r"阿拓|AT-1|robot", speaker or "", re.IGNORECASE):
        parts.append("highpass=f=100")
        parts.append("equalizer=f=3200:t=q:w=1.4:g=1.5")
    trim = "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.04:detection=peak"
    parts.extend([trim, "areverse", trim, "areverse", "loudnorm=I=-18:TP=-2:LRA=8"])
    return ",".join(parts)


def edge_ffmpeg_command(ffmpeg: str, source: Path, destination: Path, speaker: str) -> list[str]:
    return [
        ffmpeg, "-y", "-loglevel", "error", "-i", str(source),
        "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
        "-af", edge_audio_filter(speaker),
        str(destination),
    ]


def convert_speech_wav(source: Path, destination: Path, speaker: str = "") -> None:
    """Decode to 24 kHz mono 16-bit PCM, then trim and loudness-match."""
    binary = ffmpeg_bin()
    temporary = destination.with_name(f"{destination.stem}.tmp.wav")
    command = edge_ffmpeg_command(binary, source, temporary, speaker)
    proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode or not temporary.exists() or temporary.stat().st_size < MIN_WAV_BYTES:
        if temporary.exists():
            temporary.unlink()
        detail = (proc.stderr or "").strip()[-500:]
        raise RuntimeError(f"Could not convert speech to wav: {detail}")
    temporary.replace(destination)


def word_timing_sidecar(audio: Path) -> Path:
    """JSON beside a speech wav: ``line-abc.wav`` -> ``line-abc.words.json``."""
    return audio.with_name(f"{audio.stem}.words.json")


def _boundary_seconds(value: object) -> float:
    """``Communicate.stream`` offsets are 100-nanosecond ticks."""
    try:
        ticks = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if ticks < 0:
        return 0.0
    return ticks / _EDGE_TICKS_PER_SECOND


def boundaries_to_words(events: list[dict]) -> list[dict]:
    """Turn WordBoundary stream events into ``{text, start, end}`` seconds."""
    words: list[dict] = []
    for event in events:
        if str(event.get("type") or "") not in {"WordBoundary", "wordBoundary"}:
            continue
        text = str(event.get("text") or "").strip()
        if not text:
            continue
        start = _boundary_seconds(event.get("offset"))
        duration = _boundary_seconds(event.get("duration"))
        words.append({"text": text, "start": round(start, 4), "end": round(start + max(0.0, duration), 4)})
    return words


def _timing_weight(token: str) -> float:
    if re.fullmatch(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", token):
        return 1.0
    if re.fullmatch(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)?", token):
        return max(1.0, len(token) * 0.6)
    return 0.25


def iter_timing_tokens(text: str) -> list[tuple[str, float]]:
    """Spoken tokens and relative weights. CJK characters share weight; punctuation is light."""
    return [(match.group(0), _timing_weight(match.group(0))) for match in _TIMING_TOKEN.finditer(text or "")]


def _match_key(text: str) -> str:
    """Letters and CJK only, so punctuation and case do not block a word match."""
    chars: list[str] = []
    for char in text or "":
        if re.fullmatch(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", char) or char.isalnum():
            chars.append(char.casefold())
    return "".join(chars)


def distribute_token_timings(text: str, duration: float) -> list[dict]:
    """Spread ``duration`` seconds across tokens when Edge sends no word events."""
    duration = max(0.0, float(duration))
    tokens = iter_timing_tokens(text)
    if not tokens or duration <= 0:
        return []
    total = sum(weight for _, weight in tokens) or 1.0
    cursor = 0.0
    words: list[dict] = []
    for index, (token, weight) in enumerate(tokens):
        end = duration if index == len(tokens) - 1 else cursor + duration * weight / total
        words.append({"text": token, "start": round(cursor, 4), "end": round(max(cursor, end), 4)})
        cursor = end
    words[-1]["end"] = round(duration, 4)
    if words[-1]["end"] < words[-1]["start"]:
        words[-1]["end"] = words[-1]["start"]
    return words


def estimate_speech_seconds(text: str, language: str) -> float:
    """Duration guess used only when the wav header cannot be read."""
    tokens = iter_timing_tokens(text)
    if not tokens:
        return 0.4
    lang = (language or "zh").split("-")[0].lower()
    if lang in {"zh", "ja", "ko"}:
        units = sum(weight for _, weight in tokens)
        return max(0.4, units * 0.18)
    return max(0.4, len(tokens) * 0.32)


def align_word_timings(
    words: list[dict],
    wav_duration: float,
    raw_duration: float | None = None,
) -> list[dict]:
    """Shift Edge offsets for leading silence trim, then fit them inside the wav."""
    if wav_duration <= 0 or not words:
        return []
    shift = 0.0
    if raw_duration and raw_duration > wav_duration + 0.02:
        first = max(0.0, float(words[0].get("start") or 0))
        shift = min(first, raw_duration - wav_duration)
    aligned: list[dict] = []
    for word in words:
        text = str(word.get("text") or "").strip()
        if not text or "start" not in word or "end" not in word:
            continue
        try:
            raw_start = float(word["start"])
            raw_end = float(word["end"])
        except (TypeError, ValueError):
            continue
        start = max(0.0, raw_start - shift)
        end = max(start, raw_end - shift)
        aligned.append({"text": text, "start": start, "end": end})
    if not aligned:
        return []
    last = aligned[-1]["end"]
    if last > wav_duration and last > 0:
        scale = wav_duration / last
        for word in aligned:
            word["start"] = max(0.0, word["start"] * scale)
            word["end"] = min(wav_duration, max(word["start"], word["end"] * scale))
    else:
        for word in aligned:
            word["end"] = min(wav_duration, word["end"])
            if word["start"] >= wav_duration:
                word["start"] = wav_duration
    cleaned: list[dict] = []
    for word in aligned:
        start = round(float(word["start"]), 4)
        end = round(float(word["end"]), 4)
        if end <= start:
            end = round(min(wav_duration, start + 0.02), 4)
        if end <= start or start >= wav_duration:
            continue
        cleaned.append({"text": word["text"], "start": start, "end": end})
    return cleaned


def caption_words_in_window(words: list[dict], start: float, end: float) -> list[dict]:
    """Spoken words owned by ``[start, end)``, with times relative to ``start``.

    Ownership follows the word's midpoint, not a clipped overlap. A word whose
    middle sits in the next subtitle chunk stays with that chunk, even when its
    head crosses this window. Returned ``start``/``end`` keep the real bounds
    (they may extend outside the window) so a later aligner can leave pauses
    where Edge measured them.
    """
    if end <= start:
        return []
    selected: list[dict] = []
    for word in words or []:
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        try:
            word_start = float(word.get("start"))
            word_end = float(word.get("end"))
        except (TypeError, ValueError):
            continue
        if word_end <= word_start:
            continue
        midpoint = (word_start + word_end) / 2.0
        if midpoint < start or midpoint >= end:
            continue
        selected.append({
            "text": text,
            "start": round(word_start - start, 4),
            "end": round(word_end - start, 4),
        })
    selected.sort(key=lambda item: (float(item["start"]), float(item["end"])))
    return selected


def _place_tokens_on_span(tokens: list[tuple[str, float]], start: float, end: float) -> list[dict]:
    """Lay tokens inside one real word. The outer bounds stay on that word."""
    if not tokens or end <= start:
        return []
    if len(tokens) == 1:
        return [{"text": tokens[0][0], "start": round(start, 4), "end": round(end, 4)}]
    total = sum(max(weight, 0.01) for _, weight in tokens) or 1.0
    cursor = float(start)
    placed: list[dict] = []
    for index, (token, weight) in enumerate(tokens):
        if index == len(tokens) - 1:
            token_end = float(end)
        else:
            token_end = cursor + (float(end) - float(start)) * max(weight, 0.01) / total
        token_end = max(cursor, token_end)
        placed.append({"text": token, "start": round(cursor, 4), "end": round(token_end, 4)})
        cursor = token_end
    placed[-1]["end"] = round(float(end), 4)
    if placed[-1]["end"] < placed[-1]["start"]:
        placed[-1]["end"] = placed[-1]["start"]
    return placed


def _pull_unmatched_punct(
    tokens: list[tuple[str, float]],
    index: int,
) -> tuple[list[tuple[str, float]], int]:
    pulled: list[tuple[str, float]] = []
    while index < len(tokens) and not _match_key(tokens[index][0]):
        pulled.append(tokens[index])
        index += 1
    return pulled, index


def _match_caption_groups(
    tokens: list[tuple[str, float]],
    spoken: list[dict],
) -> list[tuple[list[tuple[str, float]], float, float]] | None:
    """Pair caption tokens to spoken words when the normalized text agrees.

    CJK is consumed one caption character at a time, so one Edge word can
    cover several characters without giving those characters the pause that
    belongs between words. Punctuation stays inside the neighboring word.
    """
    groups: list[tuple[list[tuple[str, float]], float, float]] = []
    leading, index = _pull_unmatched_punct(tokens, 0)
    matched = 0
    for word in spoken:
        key = _match_key(str(word.get("text") or ""))
        if not key:
            continue
        consumed: list[tuple[str, float]] = []
        built = ""
        while index < len(tokens) and len(built) < len(key):
            part = _match_key(tokens[index][0])
            if not part or not key.startswith(built + part):
                return None
            consumed.append(tokens[index])
            built += part
            index += 1
        if built != key or not consumed:
            return None
        trailing, index = _pull_unmatched_punct(tokens, index)
        groups.append((leading + consumed + trailing, float(word["start"]), float(word["end"])))
        leading = []
        matched += 1
    if matched == 0 or index != len(tokens):
        return None
    return groups


def _allocate_unmatched_tokens(tokens: list[tuple[str, float]], spoken: list[dict]) -> list[dict]:
    """Put unmatched caption tokens inside real word spans, never across a pause."""
    spans = [(float(word["start"]), float(word["end"])) for word in spoken if float(word["end"]) > float(word["start"])]
    if not tokens or not spans:
        return []
    durations = [max(0.0, end - start) for start, end in spans]
    if sum(durations) <= 0:
        durations = [1.0] * len(spans)
    weights = [max(weight, 0.01) for _, weight in tokens]
    total_weight = sum(weights) or 1.0
    total_duration = sum(durations) or 1.0
    edges: list[float] = []
    consumed_duration = 0.0
    for duration in durations:
        consumed_duration += total_weight * duration / total_duration
        edges.append(consumed_duration)
    edges[-1] = total_weight
    groups: list[list[tuple[str, float]]] = [[] for _ in spans]
    word_index = 0
    consumed = 0.0
    for token, weight in tokens:
        piece = max(weight, 0.01)
        midpoint = consumed + piece / 2.0
        while word_index < len(spans) - 1 and midpoint > edges[word_index] + 1e-9:
            word_index += 1
        groups[word_index].append((token, piece))
        consumed += piece
    placed: list[dict] = []
    for group, (start, end) in zip(groups, spans):
        placed.extend(_place_tokens_on_span(group, start, end))
    return placed


def align_caption_tokens(
    caption_text: str,
    spoken_words: list[dict] | None,
    start: float,
    end: float,
) -> list[dict]:
    """Place caption tokens on the spoken words inside one cue.

    ``start``/``end`` are seconds from the beginning of the wav. Returned
    times are relative to ``start``. When the caption matches the spoken
    words (case and punctuation ignored; CJK one character at a time), each
    token keeps that word's real start and end. Otherwise tokens are shared
    across those word spans only, so the silence between words stays empty.
    A word whose midpoint belongs to the next chunk is not used here.
    """
    window = float(end) - float(start)
    if window <= 0:
        return []
    fallback = distribute_token_timings(caption_text, window)
    owned = caption_words_in_window(spoken_words or [], start, end)
    if not owned:
        return fallback
    tokens = iter_timing_tokens(caption_text)
    if not tokens:
        return []
    matched = _match_caption_groups(tokens, owned)
    if matched is not None:
        placed: list[dict] = []
        for group, word_start, word_end in matched:
            placed.extend(_place_tokens_on_span(group, word_start, word_end))
        return placed or fallback
    placed = _allocate_unmatched_tokens(tokens, owned)
    return placed or fallback


def _probe_duration_seconds(path: Path) -> float | None:
    if not path.is_file():
        return None
    if path.suffix.lower() == ".wav":
        try:
            import wave

            with wave.open(str(path), "rb") as audio:
                rate = audio.getframerate()
                if rate <= 0:
                    return None
                return audio.getnframes() / rate
        except Exception:
            return None
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is not None and proc.returncode == 0:
        try:
            value = float((proc.stdout or "").strip())
        except ValueError:
            value = 0.0
        if value > 0:
            return value
    if path.suffix.lower() == ".mp3":
        try:
            size = path.stat().st_size
        except OSError:
            return None
        if size >= 128:
            # Edge writes audio-24khz-48kbitrate-mono-mp3. Byte length is a fallback clock.
            return size / 6000
    return None


def _read_sidecar(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    words = data.get("words")
    if not isinstance(words, list) or not words:
        return None
    return data


def publish_word_timings(
    audio: Path,
    *,
    text: str,
    voice: str,
    language: str,
    audio_rel: str,
    fresh_words: list[dict] | None,
    fresh_source: str | None = None,
    raw_duration: float | None = None,
    rate: str = "",
) -> dict | None:
    """Write the sidecar. Never raises: a timing problem must not discard the wav.

    ``fresh_words is None`` means the wav was already on disk. An existing
    sidecar is kept. A missing one is filled with token weights.
    """
    try:
        sidecar = word_timing_sidecar(audio)
        if fresh_words is None:
            existing = _read_sidecar(sidecar)
            if existing:
                return existing
        duration = _probe_duration_seconds(audio) or estimate_speech_seconds(text, language)
        source = "token-weight"
        words: list[dict] = []
        if fresh_words:
            words = align_word_timings(fresh_words, duration, raw_duration)
            if words:
                source = fresh_source or "edge-word-boundary"
        if not words:
            words = distribute_token_timings(text, duration)
            source = "token-weight"
        payload = {
            "version": 1,
            "text": text,
            "voice": voice,
            "language": language,
            "audio": audio_rel,
            "source": source,
            "rate": rate,
            "duration": round(float(duration), 4),
            "words": words,
        }
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return payload
    except Exception as exc:
        print(f"Word timing sidecar skipped: {exc}", flush=True)
        return None


def _coerce_edge_result(produced: object) -> tuple[list[dict], float | None]:
    """Accept the stream tuple, a bare word list, or a mocked ``None``."""
    if isinstance(produced, tuple) and len(produced) == 2 and isinstance(produced[0], list):
        raw = produced[1]
        duration = float(raw) if isinstance(raw, (int, float)) and raw > 0 else None
        return produced[0], duration
    if isinstance(produced, list):
        return produced, None
    return [], None


def _exception_text(exc: BaseException) -> str:
    """Type names and messages, including the chained cause Edge wrapped."""
    parts = [type(exc).__name__, str(exc)]
    seen = {id(exc)}
    current = exc
    for _ in range(4):
        cause = current.__cause__ or current.__context__
        if not isinstance(cause, BaseException) or id(cause) in seen:
            break
        seen.add(id(cause))
        parts.append(type(cause).__name__)
        parts.append(str(cause))
        current = cause
    return " ".join(parts).lower()


def _no_audio_received(exc: BaseException) -> bool:
    text = _exception_text(exc)
    return (
        "noaudioreceived" in text
        or "no audio was received" in text
        or any(marker in text for marker in _EDGE_TRANSIENT_DROP_MARKERS)
    )


def _voice_unsupported(exc: BaseException) -> bool:
    text = _exception_text(exc)
    markers = (
        "invalid voice",
        "voice not found",
        "unknown voice",
        "unsupported voice",
        "is not supported",
        "no such voice",
        "cannot find voice",
        "noaudioreceived",
        "no audio was received",
        *_EDGE_TRANSIENT_DROP_MARKERS,
    )
    return any(marker in text for marker in markers)


async def _stream_edge_mp3(
    text: str,
    voice: str,
    rate: str,
    destination: Path,
    pitch: str | None = None,
) -> list[dict]:
    try:
        communicate = _open_edge_communicate(text, voice, rate, pitch, boundary="WordBoundary")
    except TypeError:
        communicate = _open_edge_communicate(text, voice, rate, pitch)
        await communicate.save(str(destination))
        return []
    audio = bytearray()
    events: list[dict] = []
    async for chunk in communicate.stream():
        if not isinstance(chunk, dict):
            continue
        kind = chunk.get("type")
        if kind == "audio" and chunk.get("data"):
            audio.extend(chunk["data"])
        elif kind in {"WordBoundary", "wordBoundary"}:
            events.append(chunk)
    if len(audio) < 128:
        raise RuntimeError("edge-tts returned an empty audio file")
    destination.write_bytes(bytes(audio))
    return boundaries_to_words(events)


def write_edge_mp3(
    text: str,
    voice: str,
    rate: str,
    destination: Path,
    *,
    pitch: str | None = None,
) -> tuple[list[dict], float | None]:
    """Write the mp3 Edge already produced, and return word timings when the stream has them.

    A metadata failure falls back to ``Communicate.save`` so the audio path
    stays the one this renderer already shipped. ``NoAudioReceived`` is not a
    metadata failure: swallowing it would hide the only signal that this
    voice produced no audio. Empty timings mean the caller should estimate
    by token weight.
    """
    try:
        words = asyncio.run(_stream_edge_mp3(text, voice, rate, destination, pitch))
        if destination.is_file() and destination.stat().st_size >= 128:
            return words, _probe_duration_seconds(destination)
    except Exception as exc:
        if _no_audio_received(exc):
            raise
    if destination.exists():
        destination.unlink()
    communicate = _open_edge_communicate(text, voice, rate, pitch)
    asyncio.run(communicate.save(str(destination)))
    return [], _probe_duration_seconds(destination)


def synthesize_edge_file(
    text: str,
    voice: str,
    rate: str,
    destination: Path,
    speaker: str = "",
    *,
    pitch: str | None = None,
) -> tuple[list[dict], float | None]:
    """Synthesize one line, retrying the network call up to three times.

    Returns ``(word_timings, raw_mp3_seconds)``. The wav is still required to
    pass the same size check as before; timings may be empty. ``pitch`` is
    forwarded only when it is not Edge's default, so Xiaoyu and Weiguo still
    call ``write_edge_mp3(text, voice, rate, path)`` with four arguments.
    """
    global _LAST_EDGE_REQUEST_AT
    last_error: Exception | None = None
    mp3 = destination.with_suffix(".mp3")
    for attempt in range(1, EDGE_ATTEMPTS + 1):
        try:
            if mp3.exists():
                mp3.unlink()
            if _LAST_EDGE_REQUEST_AT > 0:
                elapsed = time.monotonic() - _LAST_EDGE_REQUEST_AT
                if 0 <= elapsed < EDGE_PACE_SECONDS:
                    time.sleep(EDGE_PACE_SECONDS - elapsed)
            try:
                if _uses_custom_pitch(pitch):
                    produced = write_edge_mp3(text, voice, rate, mp3, pitch=pitch)
                else:
                    produced = write_edge_mp3(text, voice, rate, mp3)
            finally:
                _LAST_EDGE_REQUEST_AT = time.monotonic()
            words, raw_duration = _coerce_edge_result(produced)
            if not mp3.is_file() or mp3.stat().st_size < 128:
                raise RuntimeError("edge-tts returned an empty audio file")
            if raw_duration is None:
                raw_duration = _probe_duration_seconds(mp3)
            convert_speech_wav(mp3, destination, speaker)
            if not destination.is_file() or destination.stat().st_size < MIN_WAV_BYTES:
                raise RuntimeError("converted speech is empty")
            return words, raw_duration
        except Exception as exc:
            last_error = exc
            if destination.exists():
                destination.unlink()
            if attempt >= EDGE_ATTEMPTS:
                break
            cooldown = (1.5 * (2 ** (attempt - 1))) if _no_audio_received(exc) else (0.5 * attempt)
            time.sleep(cooldown)
        finally:
            if mp3.exists():
                mp3.unlink()
    detail = f"{type(last_error).__name__}: {last_error}" if last_error else "unknown error"
    raise RuntimeError(f"Edge neural TTS failed after {EDGE_ATTEMPTS} attempts: {detail}") from last_error


def active_tts_engine(doc: dict) -> str:
    forced = os.environ.get("SOUNDBOOK_TTS_ENGINE", "").strip().lower()
    if forced in {"edge", "moss"}:
        return forced
    engine = str(doc.get("tts_engine") or "").strip().lower()
    if engine in {"edge", "moss"}:
        return engine
    return ""


def _manifest_path(path: Path) -> str:
    return path.as_posix()


def _usable(path: Path) -> bool:
    return path.is_file() and path.stat().st_size >= MIN_WAV_BYTES


def compact_speech_pauses(path: Path, max_pause_s: float = 0.18, outer_pad_s: float = 0.03) -> None:
    """Trim outer silence and compress long mid-sentence dead air in 16-bit PCM WAVs."""
    import array
    import math
    import wave

    if not _usable(path):
        return
    try:
        with wave.open(str(path), "rb") as handle:
            nchannels, sampwidth, framerate, nframes = (
                handle.getnchannels(), handle.getsampwidth(), handle.getframerate(), handle.getnframes()
            )
            if sampwidth != 2 or framerate <= 0 or nframes <= 0:
                return
            raw = handle.readframes(nframes)
    except wave.Error:
        return
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    win = max(1, framerate // 50)
    win_vals = win * nchannels
    total_wins = len(samples) // win_vals
    if total_wins <= 2:
        return
    silent_rms = 260.0
    quiet = []
    for idx in range(total_wins):
        start = idx * win_vals
        acc = 0
        for s in samples[start:start + win_vals]:
            acc += s * s
        quiet.append(math.sqrt(acc / win_vals) < silent_rms)
    if all(quiet):
        return
    first_active = next(i for i, q in enumerate(quiet) if not q)
    last_active = len(quiet) - 1 - next(i for i, q in enumerate(reversed(quiet)) if not q)
    pad_wins = max(0, round(outer_pad_s / 0.02))
    max_mid_wins = max(1, round(max_pause_s / 0.02))
    keep_start = max(0, first_active - pad_wins)
    keep_end = min(total_wins - 1, last_active + pad_wins)

    # Collapse contiguous quiet runs inside the utterance that exceed 0.22s (11 windows) to max_pause_s.
    kept_ranges: list[tuple[int, int]] = []
    cursor = keep_start
    pos = keep_start
    while pos <= keep_end:
        if quiet[pos] and first_active <= pos <= last_active:
            run_start = pos
            while pos <= keep_end and quiet[pos] and pos <= last_active:
                pos += 1
            if pos - run_start > 11:
                head_keep = max_mid_wins // 2
                tail_keep = max_mid_wins - head_keep
                kept_ranges.append((cursor, run_start + head_keep))
                cursor = pos - tail_keep
        else:
            pos += 1
    if cursor <= keep_end:
        kept_ranges.append((cursor, keep_end + 1))

    out_samples = array.array("h")
    fade = min(max(1, round(0.005 * framerate)) * nchannels, win_vals // 2)
    for idx, (w0, w1) in enumerate(kept_ranges):
        if w1 <= w0:
            continue
        chunk = array.array("h", samples[w0 * win_vals:w1 * win_vals])
        if idx > 0 and len(chunk) >= fade:
            for k in range(fade):
                chunk[k] = int(chunk[k] * (k / fade))
        if idx < len(kept_ranges) - 1 and len(chunk) >= fade:
            base = len(chunk) - fade
            for k in range(fade):
                chunk[base + k] = int(chunk[base + k] * ((fade - 1 - k) / fade))
        out_samples.extend(chunk)
    if len(out_samples) >= len(samples):
        return
    if len(out_samples) * 2 + 44 < MIN_WAV_BYTES:
        return
    tmp = path.with_name(f"{path.stem}-compact.wav")
    if sys.byteorder == "big":
        out_samples.byteswap()
    with wave.open(str(tmp), "wb") as out:
        out.setnchannels(nchannels)
        out.setsampwidth(sampwidth)
        out.setframerate(framerate)
        out.writeframes(out_samples.tobytes())
    tmp.replace(path)


def tighten_pacing(path: Path, language: str) -> None:
    """Short-video pacing without changing pitch or cutting any words."""
    compact_speech_pauses(path)
    speed = {"en": 1.16, "zh": 1.18, "ja": 1.12, "ko": 1.12}.get(language, 1.0)
    adjusted = path.with_name(f"{path.stem}-paced.wav")
    proc = subprocess.run(
        [ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(path), "-filter:a",
         f"atempo={speed},loudnorm=I=-18:TP=-2:LRA=8", str(adjusted)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if proc.returncode or not adjusted.exists() or adjusted.stat().st_size < MIN_WAV_BYTES:
        if adjusted.exists():
            adjusted.unlink()
        raise RuntimeError(f"Could not adjust speech pacing: {proc.stderr[-500:]}")
    adjusted.replace(path)


def moss_synthesize(runtime, **kwargs):
    """Call MOSS with text normalization enabled, and fall back if wetext is unavailable."""
    try:
        return runtime.synthesize(**kwargs, enable_wetext=True)
    except Exception:
        try:
            return runtime.synthesize(**kwargs, enable_wetext=False)
        except TypeError as exc:
            if "enable_wetext" in str(exc) or "unexpected keyword" in str(exc).lower():
                return runtime.synthesize(**kwargs)
            raise


def load_moss_runtime():
    import onnxruntime as ort
    ort.disable_telemetry_events()
    moss_dir = Path(os.environ.get("MOSS_REPO", "moss-tts-nano")).resolve()
    sys.path.insert(0, str(moss_dir))
    from onnx_tts_runtime import OnnxTtsRuntime  # type: ignore

    return OnnxTtsRuntime(
        model_dir=moss_dir / "models", thread_count=4, max_new_frames=500,
        execution_provider="cpu",
    )


def _write_manifest(manifest_path: Path, doc: dict) -> None:
    manifest_path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _edge_cache_path(output_dir: Path, language: str, voice: str, text: str) -> Path:
    return output_dir / f"line-{speech_cache_id(f'edge:{language}', voice, text)}.wav"


def _edge_fallbacks(voice: str, pitch: str | None = None) -> list[str]:
    """Classic and secondary neural names to try after a voice fails or drops.

    Ava Multilingual still falls back to Aria first. A sultry English line
    continues to ``en-US-AvaNeural`` when Aria is missing too.
    """
    found: list[str] = []
    primary = _MULTILINGUAL_FALLBACK.get(voice)
    if primary and primary != voice:
        found.append(primary)
    for extra in _EDGE_FALLBACK_CHAIN.get(voice, ()):
        if extra != voice and extra not in found:
            found.append(extra)
    if _uses_custom_pitch(pitch) and voice == "en-US-AvaMultilingualNeural":
        for extra in ("en-US-AriaNeural", "en-US-AvaNeural"):
            if extra not in found:
                found.append(extra)
    return found


def _retarget_cache_voice(cache_voice: str, current: str, nxt: str) -> str:
    """Keep a sultry rate/pitch suffix when the neural short name changes."""
    if cache_voice == current:
        return nxt
    prefix = f"{current}|"
    if cache_voice.startswith(prefix):
        return nxt + cache_voice[len(current):]
    return nxt


def render_edge_line(
    output_dir: Path,
    language: str,
    voice: str,
    text: str,
    rate: str,
    speaker: str,
    *,
    pitch: str | None = None,
    cache_voice: str | None = None,
) -> tuple[str, Path, list[dict] | None, float | None, str | None]:
    """Synthesize one cached line.

    On a cache hit the word list is ``None`` (keep or create the sidecar
    without calling Edge). After a fresh render the list may be empty; the
    source string tells the sidecar writer which clock to trust.

    ``cache_voice`` differs from ``voice`` only for Meiyin / Siren, so their
    slower delivery is not reused as a Xiaoyu or Ava cache hit.
    """
    original = voice
    cache_name = cache_voice or voice
    output = _edge_cache_path(output_dir, language, cache_name, text)
    if _usable(output):
        return voice, output, None, None, None
    words: list[dict] = []
    raw_duration: float | None = None
    try:
        words, raw_duration = synthesize_edge_file(text, voice, rate, output, speaker, pitch=pitch)
    except RuntimeError as exc:
        fallbacks = _edge_fallbacks(voice, pitch) if _voice_unsupported(exc) else []
        if not fallbacks:
            raise
        source_cache = cache_voice or original
        last_error: RuntimeError = exc
        rendered = False
        for fallback in fallbacks:
            print(f"Edge voice {original} is unavailable ({exc}), using {fallback}", flush=True)
            voice = fallback
            cache_name = _retarget_cache_voice(source_cache, original, fallback)
            output = _edge_cache_path(output_dir, language, cache_name, text)
            if _usable(output):
                return voice, output, None, None, None
            time.sleep(1.5)
            try:
                words, raw_duration = synthesize_edge_file(text, voice, rate, output, speaker, pitch=pitch)
                rendered = True
                break
            except RuntimeError as fallback_error:
                last_error = fallback_error
                if not _voice_unsupported(fallback_error):
                    raise RuntimeError(f"{fallback_error} | original: {exc}") from exc
        if not rendered:
            raise RuntimeError(f"{last_error} | original: {exc}") from exc
    source = "edge-word-boundary" if words else "token-weight"
    return voice, output, words, raw_duration, source


def _store_line_timing(
    record: dict,
    *,
    file_key: str,
    pointer_key: str,
    words_key: str,
    audio: Path,
    text: str,
    voice: str,
    language: str,
    rate: str,
    fresh_words: list[dict] | None,
    fresh_source: str | None,
    raw_duration: float | None,
    mark_speech: bool,
) -> None:
    record[file_key] = _manifest_path(audio)
    if mark_speech:
        record.setdefault("role", "speech")
    payload = publish_word_timings(
        audio,
        text=text,
        voice=voice,
        language=language,
        audio_rel=_manifest_path(audio),
        fresh_words=fresh_words,
        fresh_source=fresh_source,
        raw_duration=raw_duration,
        rate=rate,
    )
    if not payload:
        return
    record[pointer_key] = _manifest_path(word_timing_sidecar(audio))
    words = payload.get("words")
    if isinstance(words, list):
        record[words_key] = words


def synthesize_edge(manifest_path: Path, doc: dict) -> None:
    language = str(doc.get("language") or "zh")
    default_voice = DEFAULT_VOICE.get(language, "Weiguo")
    output_dir = Path("media/tts")
    output_dir.mkdir(parents=True, exist_ok=True)
    rate = str(doc.get("tts_rate") or "").strip() or edge_rate(language)
    requested_voices = [str(doc.get("intro_tts_voice") or default_voice)]
    for track in doc.get("audio_tracks", []):
        requested_voices.append(str(track.get("tts_voice") or default_voice))
    available = (
        edge_voice_names()
        if any(prefers_multilingual_alias(item, language) for item in requested_voices)
        else None
    )

    def edge_voice(requested: str, speaker: str) -> str:
        return resolve_edge_voice(requested or default_voice, language, speaker, available)

    def line_plan(requested: str, speaker: str, text: str) -> tuple[str, str, str | None, str, Path]:
        """Neural voice, rate, optional pitch, cache identity, and wav path for one line.

        Meiyin / Siren slow the rate and drop the pitch. Every other persona keeps
        ``rate`` and omits pitch, so the cache path stays ``edge:{language}+neural+text``.
        """
        persona = (requested or default_voice).strip() or default_voice
        neural = edge_voice(persona, speaker)
        custom = sultry_prosody(persona, language)
        if custom:
            line_rate, pitch = custom
        else:
            line_rate, pitch = rate, None
        if _uses_custom_pitch(pitch) or line_rate != rate:
            cache_voice = f"{neural}|{line_rate}|{pitch or '+0Hz'}"
        else:
            cache_voice = neural
        output = _edge_cache_path(output_dir, language, cache_voice, text)
        return neural, line_rate, pitch, cache_voice, output

    degraded_voices: dict[str, str] = {}

    def apply_degraded(voice: str, cache_voice: str) -> tuple[str, str]:
        replacement = degraded_voices.get(voice)
        if not replacement:
            return voice, cache_voice
        return replacement, _retarget_cache_voice(cache_voice, voice, replacement)

    def bind_intro(voice: str, text: str, line_rate: str, pitch: str | None, cache_voice: str) -> str:
        requested_voice = voice
        voice, cache_voice = apply_degraded(voice, cache_voice)
        used, output, fresh_words, raw_duration, source = render_edge_line(
            output_dir, language, voice, text, line_rate, "片头",
            pitch=pitch, cache_voice=cache_voice,
        )
        if used != requested_voice:
            degraded_voices[requested_voice] = used
        _store_line_timing(
            doc, file_key="intro_voice_file", pointer_key="intro_word_timings_file",
            words_key="intro_word_timings", audio=output, text=text, voice=used,
            language=language, rate=line_rate, fresh_words=fresh_words, fresh_source=source,
            raw_duration=raw_duration, mark_speech=False,
        )
        return used

    def bind_track(
        track: dict,
        voice: str,
        text: str,
        speaker: str,
        line_rate: str,
        pitch: str | None,
        cache_voice: str,
    ) -> tuple[str, Path]:
        requested_voice = voice
        voice, cache_voice = apply_degraded(voice, cache_voice)
        used, output, fresh_words, raw_duration, source = render_edge_line(
            output_dir, language, voice, text, line_rate, speaker,
            pitch=pitch, cache_voice=cache_voice,
        )
        if used != requested_voice:
            degraded_voices[requested_voice] = used
        _store_line_timing(
            track, file_key="file", pointer_key="word_timings_file", words_key="word_timings",
            audio=output, text=text, voice=used, language=language, rate=line_rate,
            fresh_words=fresh_words, fresh_source=source, raw_duration=raw_duration,
            mark_speech=True,
        )
        return used, output

    intro_text = normalize_tts_text(str(doc.get("intro_tts_text") or ""), language)
    intro_speaker = "片头"
    intro_voice, intro_rate, intro_pitch, intro_cache, intro_output = line_plan(
        str(doc.get("intro_tts_voice") or default_voice), intro_speaker, intro_text,
    )
    tracks = []
    for track in doc.get("audio_tracks", []):
        text = normalize_tts_text(str(track.get("tts_text") or ""), language)
        if not text:
            continue
        speaker = str(track.get("speaker") or "")
        voice, line_rate, pitch, cache_voice, output = line_plan(
            str(track.get("tts_voice") or default_voice), speaker, text,
        )
        tracks.append((track, voice, text, speaker, output, line_rate, pitch, cache_voice))

    missing_intro = bool(intro_text) and not _usable(intro_output)
    missing_lines = [item for item in tracks if not _usable(item[4])]
    if not missing_intro and not missing_lines:
        if intro_text:
            bind_intro(intro_voice, intro_text, intro_rate, intro_pitch, intro_cache)
        for track, voice, text, speaker, _output, line_rate, pitch, cache_voice in tracks:
            bind_track(track, voice, text, speaker, line_rate, pitch, cache_voice)
        _write_manifest(manifest_path, doc)
        print(f"Edge cache linked: {len(tracks)} speech tracks", flush=True)
        return

    if intro_text:
        used_intro = bind_intro(intro_voice, intro_text, intro_rate, intro_pitch, intro_cache)
        print(f"Edge intro: {len(intro_text)} characters, voice {used_intro}", flush=True)
    count = 0
    for track, voice, text, speaker, _output, line_rate, pitch, cache_voice in tracks:
        count += 1
        used, output = bind_track(track, voice, text, speaker, line_rate, pitch, cache_voice)
        print(f"Edge speech {count}: {len(text)} characters, voice {used}, {output.stat().st_size} bytes", flush=True)
    if count == 0:
        raise RuntimeError("Edge render has no spoken lines")
    _write_manifest(manifest_path, doc)


_SULTRY_MOSS_CHAIN: dict[str, tuple[str, ...]] = {
    "zh": ("Lingyu", "Xiaoyu", "Yuewen"),
    "en": ("Ava", "Bella"),
    "ja": ("Mortis", "Saki", "Soyo", "Umiri"),
    "ko": ("Lingyu", "Xiaoyu", "Yuewen"),
}
_MOSS_CANONICAL_VOICES = {
    "Junhao", "Zhiming", "Weiguo", "Xiaoyu", "Yuewen", "Lingyu",
    "Ava", "Bella", "Adam", "Nathan",
    "Soyo", "Saki", "Mortis", "Umiri", "Mei", "Anon", "Arisa",
}
_MOSS_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "en": {
        "longxiaochun": ("Ava", "Bella"),
        "longanyang": ("Bella", "Ava"),
        "lingyu": ("Ava", "Bella"),
        "xiaoyu": ("Ava", "Bella"),
        "yuewen": ("Bella", "Ava"),
        "longcheng": ("Nathan", "Adam"),
        "junhao": ("Nathan", "Adam"),
        "longhua": ("Adam", "Nathan"),
        "weiguo": ("Adam", "Nathan"),
        "longshu": ("Nathan", "Adam"),
        "zhiming": ("Nathan", "Adam"),
    },
    "ja": {
        "longxiaochun": ("Mortis", "Saki"),
        "lingyu": ("Mortis", "Saki"),
        "xiaoyu": ("Saki", "Soyo"),
        "ava": ("Mortis", "Saki"),
    },
    "zh": {
        "longxiaochun": ("Lingyu", "Xiaoyu"),
        "longanyang": ("Yuewen", "Xiaoyu"),
        "ava": ("Lingyu", "Xiaoyu"),
        "bella": ("Yuewen", "Xiaoyu"),
        "longcheng": ("Junhao", "Weiguo"),
        "longhua": ("Weiguo", "Junhao"),
        "longshu": ("Zhiming", "Junhao"),
        "nathan": ("Junhao", "Weiguo"),
        "adam": ("Weiguo", "Junhao"),
    },
    "ko": {
        "longxiaochun": ("Lingyu", "Xiaoyu"),
        "longanyang": ("Yuewen", "Xiaoyu"),
        "ava": ("Lingyu", "Xiaoyu"),
        "bella": ("Yuewen", "Xiaoyu"),
        "longcheng": ("Junhao", "Weiguo"),
        "longhua": ("Weiguo", "Junhao"),
        "longshu": ("Zhiming", "Junhao"),
        "nathan": ("Junhao", "Weiguo"),
        "adam": ("Weiguo", "Junhao"),
    },
}


def resolve_moss_voice(voice: str, language: str, available: set[str] | None = None) -> str:
    """Resolve persona names (including Meiyin/Siren) and aliases to a built-in MOSS 0.1B voice."""
    lang = (language or "zh").split("-")[0].lower()
    sultry_chain = _SULTRY_MOSS_CHAIN.get(lang, _SULTRY_MOSS_CHAIN["zh"])
    requested = (voice or "").strip()
    key = _voice_key(requested)
    aliases = _MOSS_ALIASES.get(lang, _MOSS_ALIASES["zh"])
    if not requested or _is_sultry(requested):
        candidates: tuple[str, ...] = sultry_chain
    elif key in aliases:
        candidates = (*aliases[key], *sultry_chain)
    elif available is not None and requested in available:
        return requested
    elif requested in _MOSS_CANONICAL_VOICES:
        candidates = (requested, *sultry_chain)
    else:
        candidates = sultry_chain
    if available is None:
        return candidates[0]
    for candidate in candidates:
        if candidate in available:
            return candidate
    if available:
        return sorted(available)[0]
    return candidates[0]


def synthesize_moss(manifest_path: Path, doc: dict) -> None:
    language = str(doc.get("language") or "zh")
    default_voice = DEFAULT_VOICE.get(language, "Meiyin")
    output_dir = Path("media/moss")
    output_dir.mkdir(parents=True, exist_ok=True)
    intro_text = normalize_tts_text(str(doc.get("intro_tts_text") or ""), language)
    intro_raw_voice = str(doc.get("intro_tts_voice") or default_voice)
    intro_output = output_dir / "intro.wav"
    tracks = []
    for track in doc.get("audio_tracks", []):
        text = normalize_tts_text(str(track.get("tts_text") or ""), language)
        if not text:
            continue
        raw_voice = str(track.get("tts_voice") or default_voice)
        pre_voice = resolve_moss_voice(raw_voice, language)
        tracks.append((track, raw_voice, pre_voice, text))
    cached_paths = [
        (track, output_dir / f"line-{speech_cache_id(f'moss-v2:{language}', pre_voice, text)}.wav")
        for track, _raw_voice, pre_voice, text in tracks
    ]
    missing_intro = bool(intro_text) and not _usable(intro_output)
    missing_lines = [
        (track, raw_voice, text, output)
        for (track, raw_voice, _pre_voice, text), (_, output) in zip(tracks, cached_paths)
        if not _usable(output)
    ]

    # On rerenders, exact episode caches already contain paced WAVs. Link those
    # files to the manifest without importing or installing the MOSS runtime.
    if not missing_intro and not missing_lines:
        if intro_text:
            doc["intro_voice_file"] = _manifest_path(intro_output)
        for track, output in cached_paths:
            track["file"] = _manifest_path(output)
        _write_manifest(manifest_path, doc)
        print(f"MOSS cache linked: {len(cached_paths)} speech tracks", flush=True)
        return

    runtime = load_moss_runtime()
    voice_rows = runtime.list_builtin_voices()
    available_voices = {str(row["voice"]) for row in voice_rows}
    if not voice_rows:
        raise RuntimeError("MOSS model has no built-in voices")
    fallback_voice = str(voice_rows[0]["voice"])

    def moss_kwargs(text: str, voice: str, output: Path) -> dict:
        return {
            "text": text,
            "voice": voice,
            "output_audio_path": output,
            "sample_mode": "fixed",
            "do_sample": True,
            "streaming": False,
            "max_new_frames": 500,
            "voice_clone_max_text_tokens": 65,
            "enable_normalize_tts_text": True,
        }

    if intro_text:
        intro_voice = resolve_moss_voice(intro_raw_voice, language, available_voices)
        if intro_voice not in available_voices:
            intro_voice = fallback_voice
        if not _usable(intro_output):
            intro_result = moss_synthesize(runtime, **moss_kwargs(intro_text, intro_voice, intro_output))
            if not _usable(intro_output) or not intro_result["text_chunks"]:
                raise RuntimeError("MOSS could not synthesize the episode announcement")
            tighten_pacing(intro_output, language)
        doc["intro_voice_file"] = _manifest_path(intro_output)
        print(f"MOSS intro: {len(intro_text)} characters, voice {intro_voice}", flush=True)
    count = 0
    for track, raw_voice, _pre_voice, text in tracks:
        count += 1
        voice = resolve_moss_voice(raw_voice, language, available_voices)
        if voice not in available_voices:
            voice = fallback_voice
        cache_id = speech_cache_id(f"moss-v2:{language}", voice, text)
        output = output_dir / f"line-{cache_id}.wav"
        if not _usable(output):
            result = moss_synthesize(runtime, **moss_kwargs(text, voice, output))
            if not _usable(output) or not result["text_chunks"]:
                raise RuntimeError(f"MOSS could not synthesize line {count}")
            tighten_pacing(output, language)
        track["file"] = _manifest_path(output)
        print(
            f"MOSS speech {count}: {len(text)} characters, voice {voice}, {output.stat().st_size} bytes",
            flush=True,
        )
    if count == 0:
        raise RuntimeError("MOSS render has no spoken lines")
    _write_manifest(manifest_path, doc)


def synthesize(manifest_path: Path) -> None:
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    engine = active_tts_engine(doc)
    if engine == "edge":
        synthesize_edge(manifest_path, doc)
    elif engine == "moss":
        synthesize_moss(manifest_path, doc)


if __name__ == "__main__":
    synthesize(Path(sys.argv[1]))
