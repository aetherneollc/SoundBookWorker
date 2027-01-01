"""Dialogue-led voice synthesis (Gemini 3.8 Flash TTS with verification + Edge TTS fallback)."""
from __future__ import annotations

import asyncio
import difflib
import re
import subprocess
from pathlib import Path
from typing import Any

from .gemini import GeminiClient
from .schema import Bible, DialogueLine, ShotPlan, apply_dialogue_timing_and_splits
from .state import AssetRecord, StateStore

EDGE_VOICE_BY_LANG = {
    "zh": ("zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"),
    "ja": ("ja-JP-NanamiNeural", "ja-JP-KeitaNeural"),
    "en": ("en-US-AriaNeural", "en-US-GuyNeural"),
    "ko": ("ko-KR-SunHiNeural", "ko-KR-InJoonNeural"),
}

EDGE_VOICE_OVERRIDES = {
    "lin_xia": "zh-CN-XiaoxiaoNeural",
    "林夏": "zh-CN-XiaoxiaoNeural",
    "lu_chuan": "zh-CN-YunxiNeural",
    "陆川": "zh-CN-YunxiNeural",
}


def display_text(text: str) -> str:
    """Strip inline vocal tags like <laugh>/<short pause> for subtitle display, keeping ellipses."""
    raw = re.sub(r"<[^>]+>", "", text or "")
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def clean_tts_text(text: str) -> tuple[str, float]:
    """Preserve <...> inline vocal tags, convert leading ellipses to pause seconds, and replace internal ellipses with <short pause>."""
    raw = (text or "").strip()
    lead_pause_s = 0.0
    m_lead = re.match(r"^(?:[\s]*(?:…+|\.{3,}))+", raw)
    if m_lead:
        groups = re.findall(r"…+|\.{3,}", m_lead.group(0))
        lead_pause_s = round(0.35 * len(groups), 2)
        raw = raw[m_lead.end():]
    raw = re.sub(r"(?:…+|\.{3,}|[\s])+$", "", raw)
    raw = re.sub(r"\s*(?:…+|\.{3,})\s*", " <short pause> ", raw)
    raw = re.sub(r"(?:<short pause>\s*){2,}", "<short pause> ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw, lead_pause_s


def _normalize_for_match(text: str) -> str:
    stripped = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"[\s\W_]+", "", stripped.lower(), flags=re.UNICODE)


def probe_audio_duration(path: Path, ffmpeg: str) -> float:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if m:
        return max(0.2, int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]))
    return 2.0


def _loudnorm_to_wav(ffmpeg: str, src: Path, dst: Path, *, trim_silence: bool = False, lead_pause_s: float = 0.0) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    filters: list[str] = []
    if trim_silence:
        filters.append(
            "silenceremove=start_periods=1:start_threshold=-45dB:"
            "stop_periods=-1:stop_threshold=-45dB:stop_duration=0.6"
        )
    if lead_pause_s > 0:
        ms = int(round(lead_pause_s * 1000))
        filters.append(f"adelay={ms}|{ms}")
    filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin", "-i", str(src),
            "-af", ",".join(filters),
            "-ar", "48000", "-ac", "2",
            str(dst),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg loudnorm failed on {src}: {proc.stderr.decode('utf-8', 'replace')[-800:]}")


async def _edge_tts_save(text: str, voice: str, out_mp3: Path, *, rate: str = "-5%") -> None:
    import edge_tts

    comm = edge_tts.Communicate(text, voice, rate=rate)
    await comm.save(str(out_mp3))


def _edge_fallback_voice(language: str, char_index: int, speaker: str = "") -> str:
    if language == "zh" and speaker in EDGE_VOICE_OVERRIDES:
        return EDGE_VOICE_OVERRIDES[speaker]
    pair = EDGE_VOICE_BY_LANG.get(language, EDGE_VOICE_BY_LANG["zh"])
    return pair[char_index % len(pair)]


def _max_expected_duration(cleaned_text: str, lead_pause_s: float, language: str = "zh") -> float:
    num_tags = len(re.findall(r"<[^>]+>", cleaned_text or ""))
    lang_base = (language or "zh").strip().lower().replace("_", "-").split("-", 1)[0]
    if lang_base not in ("zh", "cmn", "ja", "jp", "ko", "kr", "yue"):
        stripped = re.sub(r"<[^>]+>", " ", cleaned_text or "")
        n_words = max(1, len(re.findall(r"[A-Za-z0-9'\u00C0-\u024F]+", stripped)))
        return max(2.2, round(0.55 * n_words + 1.4 + lead_pause_s + 0.6 * num_tags, 3))
    n_chars = max(1, len(_normalize_for_match(cleaned_text)))
    return round(0.42 * n_chars + 1.0 + lead_pause_s + 0.6 * num_tags, 3)


def _synthesize_one_line(
    *,
    line: DialogueLine,
    shot_id: str,
    li: int,
    bible: Bible,
    language: str,
    char_index: int,
    voice_dir: Path,
    wav_path: Path,
    gemini: GeminiClient,
    ffmpeg: str,
    tts_provider: str = "gemini",
    max_gemini_attempts: int = 3,
) -> dict[str, Any]:
    cleaned_text, lead_pause_s = clean_tts_text(line.text)
    target_norm = _normalize_for_match(cleaned_text)
    max_dur = _max_expected_duration(cleaned_text, lead_pause_s)
    ch = bible.character_by_id_or_name(line.speaker)
    voice_name = ch.voice if ch else "Kore"
    # Pass only short per-line style (never the long character bio paragraph).
    short_style = (line.style or "").strip()

    best_attempt: dict[str, Any] | None = None
    attempts_used = 0
    engine = ""
    transcript = ""
    ratio: float | None = None
    verify_status = ""

    if tts_provider == "gemini":
        for attempt in range(1, max(1, max_gemini_attempts) + 1):
            attempts_used = attempt
            raw_out = voice_dir / f"{shot_id}_{li:02d}.a{attempt}.raw.wav"
            cand_wav = voice_dir / f"{shot_id}_{li:02d}.a{attempt}.wav"
            try:
                gemini.tts(cleaned_text, voice=voice_name, style=short_style, out_path=raw_out)
                _loudnorm_to_wav(ffmpeg, raw_out, cand_wav, trim_silence=True, lead_pause_s=lead_pause_s)
                dur = probe_audio_duration(cand_wav, ffmpeg)
            except Exception as exc:
                print(f"[voice] Gemini TTS attempt {attempt} failed on {shot_id}:{li}: {exc}", flush=True)
                continue

            dur_ok = dur <= max_dur
            cand_transcript = ""
            cand_ratio: float | None = None
            cand_status = "ok"
            try:
                cand_transcript = gemini.transcribe(cand_wav)
                trans_norm = _normalize_for_match(cand_transcript)
                cand_ratio = round(difflib.SequenceMatcher(None, target_norm, trans_norm).ratio(), 3)
                passed = cand_ratio >= 0.85 and dur_ok
            except Exception as exc:
                print(f"[voice] verify_skipped on {shot_id}:{li} attempt {attempt}: {exc}", flush=True)
                cand_status = "verify_skipped"
                passed = dur_ok

            info = {
                "wav": cand_wav,
                "dur": dur,
                "ratio": cand_ratio,
                "transcript": cand_transcript,
                "status": cand_status,
                "passed": passed,
            }
            if best_attempt is None or (info["ratio"] or 0.0) > (best_attempt["ratio"] or 0.0):
                best_attempt = info

            print(
                f"[voice] {shot_id}:{li} try {attempt}/{max_gemini_attempts} dur={dur:.2f}s (max {max_dur:.2f}s) "
                f"ratio={cand_ratio} status={cand_status} passed={passed} tr={cand_transcript!r}",
                flush=True,
            )
            if passed:
                cand_wav.replace(wav_path)
                engine = "gemini-3.8-flash-tts"
                transcript = cand_transcript
                ratio = cand_ratio
                verify_status = cand_status
                break

    if not engine:
        edge_voice = _edge_fallback_voice(language, char_index, line.speaker)
        edge_text = display_text(cleaned_text)
        raw_mp3 = voice_dir / f"{shot_id}_{li:02d}.edge.raw.mp3"
        asyncio.run(_edge_tts_save(edge_text, edge_voice, raw_mp3, rate="-5%"))
        _loudnorm_to_wav(ffmpeg, raw_mp3, wav_path, trim_silence=True, lead_pause_s=lead_pause_s)
        engine = f"edge:{edge_voice}"
        verify_status = "edge_fallback"
        transcript = best_attempt["transcript"] if best_attempt else ""
        ratio = best_attempt["ratio"] if best_attempt else None

    dur = probe_audio_duration(wav_path, ffmpeg)
    return {
        "shot_id": shot_id,
        "line_index": li,
        "speaker": line.speaker,
        "text": line.text,
        "cleaned_text": cleaned_text,
        "lead_pause_s": lead_pause_s,
        "transcript": transcript,
        "ratio": ratio,
        "duration_s": round(dur, 3),
        "max_duration_s": max_dur,
        "engine": engine,
        "attempts": attempts_used,
        "verify_status": verify_status,
        "wav_path": str(wav_path),
    }


def synthesize_voices(
    *,
    plan: ShotPlan,
    bible: Bible,
    voice_dir: Path,
    gemini: GeminiClient,
    state: StateStore,
    ffmpeg: str,
    tts_provider: str = "gemini",
) -> ShotPlan:
    voice_dir.mkdir(parents=True, exist_ok=True)
    char_order = {c.id: idx for idx, c in enumerate(bible.characters)}
    char_order.update({c.name: idx for idx, c in enumerate(bible.characters)})

    for shot in plan.shots:
        for li, line in enumerate(shot.dialogue):
            asset_id = f"voice:{shot.id}:{li}"
            wav_path = voice_dir / f"{shot.id}_{li:02d}.wav"
            if state.is_done(asset_id, require_local=True):
                rec = state.get(asset_id)
                assert rec is not None
                line.audio_path = rec.local_path
                line.duration_s = probe_audio_duration(Path(rec.local_path), ffmpeg)
                line.voice_engine = rec.model or "cached"
                continue

            info = _synthesize_one_line(
                line=line,
                shot_id=shot.id,
                li=li,
                bible=bible,
                language=plan.language,
                char_index=char_order.get(line.speaker, li),
                voice_dir=voice_dir,
                wav_path=wav_path,
                gemini=gemini,
                ffmpeg=ffmpeg,
                tts_provider=tts_provider,
            )
            line.audio_path = str(wav_path)
            line.duration_s = info["duration_s"]
            line.voice_engine = info["engine"]
            state.put(
                asset_id,
                AssetRecord(status="done", local_path=str(wav_path), model=info["engine"]),
            )

    # Apply dialogue-led timing and split shots that exceed the clip length limit.
    plan.shots = apply_dialogue_timing_and_splits(plan.shots, max_duration_s=8.0)
    return plan


def revoice_dialogue(
    *,
    plan: ShotPlan,
    bible: Bible,
    voice_dir: Path,
    gemini: GeminiClient,
    state: StateStore,
    ffmpeg: str,
    ab_dir: Path | None = None,
    tts_provider: str = "gemini",
) -> dict[str, Any]:
    """Re-synthesize all dialogue lines in-place without changing shot IDs or durations."""
    voice_dir.mkdir(parents=True, exist_ok=True)
    if ab_dir is not None:
        ab_dir.mkdir(parents=True, exist_ok=True)
    char_order = {c.id: idx for idx, c in enumerate(bible.characters)}
    char_order.update({c.name: idx for idx, c in enumerate(bible.characters)})
    rows: list[dict[str, Any]] = []

    for shot in plan.shots:
        used_s = 0.25
        for li, line in enumerate(shot.dialogue):
            asset_id = f"voice:{shot.id}:{li}"
            wav_path = voice_dir / f"{shot.id}_{li:02d}.wav"
            info = _synthesize_one_line(
                line=line,
                shot_id=shot.id,
                li=li,
                bible=bible,
                language=plan.language,
                char_index=char_order.get(line.speaker, li),
                voice_dir=voice_dir,
                wav_path=wav_path,
                gemini=gemini,
                ffmpeg=ffmpeg,
                tts_provider=tts_provider,
            )
            line.audio_path = str(wav_path)
            line.duration_s = info["duration_s"]
            line.voice_engine = info["engine"]
            state.put(
                asset_id,
                AssetRecord(status="done", local_path=str(wav_path), model=info["engine"]),
            )
            remaining = shot.duration_s - used_s
            if info["duration_s"] > remaining:
                print(
                    f"[revoice] WARNING: {shot.id}:{li} duration {info['duration_s']:.2f}s exceeds "
                    f"remaining shot time {remaining:.2f}s (shot duration kept at {shot.duration_s:.2f}s)",
                    flush=True,
                )
            used_s += info["duration_s"] + 0.18

            if ab_dir is not None:
                try:
                    edge_voice = _edge_fallback_voice(plan.language, char_order.get(line.speaker, li), line.speaker)
                    cleaned_text, lead_pause_s = clean_tts_text(line.text)
                    edge_text = display_text(cleaned_text)
                    edge_mp3 = ab_dir / f"edge_{shot.id}_{li:02d}.raw.mp3"
                    edge_wav = ab_dir / f"edge_{shot.id}_{li:02d}.wav"
                    asyncio.run(_edge_tts_save(edge_text, edge_voice, edge_mp3, rate="-5%"))
                    _loudnorm_to_wav(ffmpeg, edge_mp3, edge_wav, trim_silence=True, lead_pause_s=lead_pause_s)
                    info["edge_ab_wav"] = str(edge_wav)
                    info["edge_voice"] = edge_voice
                except Exception as exc:
                    print(f"[revoice] WARNING: edge AB sample failed on {shot.id}:{li}: {exc}", flush=True)
                    info["edge_ab_error"] = str(exc)

            rows.append(info)

    return {
        "line_count": len(rows),
        "gemini_count": sum(1 for r in rows if str(r["engine"]).startswith("gemini")),
        "edge_count": sum(1 for r in rows if str(r["engine"]).startswith("edge")),
        "lines": rows,
    }
