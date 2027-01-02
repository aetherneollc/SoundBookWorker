"""Phase B5: Separate native clip audio, keep good native performances, and synthesize via IndexTTS-2.5 + ranked fallbacks."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .audio_tools import (
    decide_native,
    separate_vocals,
    text_ratio,
    time_fit,
    transcribe,
    vad_segments,
)
from .config import get_setting
from .conform import _probe_media_duration
from .fal_tts import MINIMAX_VOICE_MAP, FalTTS, map_emotion
from .gemini import GeminiClient
from .schema import Bible, DialogueLine, Shot, ShotPlan
from .state import AssetRecord, StateStore
from .voice import (
    _loudnorm_to_wav,
    _max_expected_duration,
    clean_tts_text,
    display_text,
    probe_audio_duration,
)

# User-verified ears-on ranking (never fall back to Edge TTS or Gemini 2.5 Flash).
TTS_FALLBACK_ORDER: tuple[str, ...] = (
    "local_indextts",
    "indextts",
    "gemini_38",
    "minimax",
    "gemini_25_pro",
)

_ENGINE_ALIASES: dict[str, str] = {
    "local_indextts": "local_indextts",
    "index-tts-2.5": "local_indextts",
    "indextts-2.5": "local_indextts",
    "indextts2.5": "local_indextts",
    "indextts_2_5": "local_indextts",
    "indextts-2.5-mnn": "local_indextts",
    "indextts": "indextts",
    "indextts-2": "indextts",
    "indextts2": "indextts",
    "fal_indextts": "indextts",
    "gemini": "gemini_38",
    "gemini_38": "gemini_38",
    "gemini-3.8-flash-tts": "gemini_38",
    "minimax": "minimax",
    "minimax_hd": "minimax",
    "gemini_25_pro": "gemini_25_pro",
    "gemini-2.5-pro": "gemini_25_pro",
    "gemini-2.5-pro-preview-tts": "gemini_25_pro",
    "siliconflow_cosyvoice": "siliconflow_cosyvoice",
    "siliconflow_moss": "siliconflow_moss",
}

_KNOWN_MALE_GEMINI_VOICES = {
    "puck", "charon", "fenrir", "orus", "enceladus", "iapetus", "umbriel",
    "algieba", "algenib", "rasalgethi", "alnilam", "schedar", "achird",
    "zubenelgenubi", "sadachbia", "sadaltager",
}

_DEFAULT_SEED_LINES: dict[str, str] = {
    "zh": "今天天气不错，我们按计划开始吧，别紧张，慢慢说就行。",
    "yue": "今日天气几好，我哋按计划开始啦，唔好紧张，慢慢讲就得。",
    "en": "The weather looks clear today. Let us stick to the plan and take it one step at a time.",
    "ja": "今日はいい天気だね。焦らずに、予定どおり少しずつ進めていこう。",
    "ko": "오늘은 날씨가 좋네요. 서두르지 말고 계획대로 차근차근 진행해 봅시다.",
}


def _normalize_engine(raw: str | None) -> str:
    key = (raw or "").strip().lower()
    if not key:
        return "local_indextts"
    return _ENGINE_ALIASES.get(key, key)


def _norm_lang(lang: str | None) -> str:
    raw = (lang or "zh").strip().lower().replace("_", "-")
    base = raw.split("-", 1)[0]
    if base in ("zh", "cmn"):
        return "zh"
    if base == "jp":
        return "ja"
    if base == "kr":
        return "ko"
    return base or "zh"


def _extract_native_window(clip_path: Path, dst_wav: Path, *, trim_head_s: float, duration_s: float, ffmpeg: str) -> bool:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    if dst_wav.is_file() and dst_wav.stat().st_size > 1000:
        return True
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin",
            "-ss", f"{max(0.0, trim_head_s):.3f}",
            "-i", str(clip_path),
            "-t", f"{max(0.2, duration_s):.3f}",
            "-vn", "-ar", "48000", "-ac", "2", str(dst_wav),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    return proc.returncode == 0 and dst_wav.is_file() and dst_wav.stat().st_size > 1000


def _cut_loudnorm(src_wav: Path, dst_wav: Path, *, start_s: float, end_s: float, ffmpeg: str) -> None:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.2, end_s - start_s)
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin",
            "-ss", f"{max(0.0, start_s):.3f}",
            "-i", str(src_wav),
            "-t", f"{dur:.3f}",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ar", "48000", "-ac", "2", str(dst_wav),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg cut_loudnorm failed on {src_wav}: {proc.stderr.decode('utf-8', 'replace')[-500:]}")


def _convert_raw_48k_headroom(src_wav: Path, dst_wav: Path, ffmpeg: str, *, gain_db: float = -1.0) -> None:
    """Convert raw TTS WAV to 48 kHz stereo PCM with headroom to avoid 0 dBFS peaks."""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    af = f"volume={gain_db:.1f}dB" if abs(gain_db) > 1e-4 else "anull"
    cv = subprocess.run(
        [
            ffmpeg, "-y", "-nostdin",
            "-i", str(src_wav),
            "-af", af,
            "-ar", "48000", "-ac", "2",
            "-sample_fmt", "s16",
            str(dst_wav),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=120,
    )
    if cv.returncode != 0 or not dst_wav.is_file() or dst_wav.stat().st_size <= 1000:
        raise RuntimeError(
            f"ffmpeg convert failed ({src_wav} -> {dst_wav}): {cv.stderr.decode('utf-8', 'replace')[-400:]}"
        )


def _pick_fallback_ref(speaker: str, out_dir: Path) -> Path | None:
    candidates = [
        out_dir / "voice_refs" / f"{speaker}.wav",
        out_dir / "bible_shared" / "voice_refs" / f"{speaker}.wav",
    ]
    legacy = {
        "lin_xia": [out_dir / "voice_v3" / "s03_04_00.wav", out_dir / "voice" / "s03_04_00.wav"],
        "lu_chuan": [out_dir / "voice_v3" / "s05_06_00.wav", out_dir / "voice" / "s05_06_00.wav"],
    }.get(speaker, [])
    candidates.extend(legacy)
    for p in candidates:
        if p.is_file() and p.stat().st_size > 1000:
            return p
    return None


def _pick_minimax_voice(speaker: str, bible: Bible, language: str = "zh") -> str:
    lang_base = _norm_lang(language)
    if lang_base in ("zh", "yue") and speaker in MINIMAX_VOICE_MAP:
        return MINIMAX_VOICE_MAP[speaker]
    ch = bible.character_by_id_or_name(speaker)
    is_male = False
    if ch is not None:
        voice_low = (ch.voice or "").strip().lower()
        meta_low = f"{ch.appearance} {ch.voice_style} {ch.voice_hint}".lower()
        if voice_low in _KNOWN_MALE_GEMINI_VOICES:
            is_male = True
        elif any(tok in meta_low for tok in (" man", "male", "boy", "guy", "father", "brother", "男", "叔", "哥", "父")):
            if not any(ftok in meta_low for ftok in ("woman", "female", "girl", "女", "姐", "母")):
                is_male = True
    if lang_base == "en":
        return "English_Trustworthy_Man" if is_male else "English_Graceful_Lady"
    return "male-qn-jingying" if is_male else "female-shaonv"


def _resolve_speaker_refs(
    *,
    plan: ShotPlan,
    bible: Bible,
    out_dir: Path,
    keep_refs: dict[str, tuple[float, Path]],
    gemini: GeminiClient,
    ffmpeg: str,
) -> dict[str, Path | None]:
    """4-tier speaker timbre reference resolver:
    1. Kept native Veo WAV (persisted to voice_refs/)
    2. Persistent voice_refs/ (or shared bible_shared/voice_refs/ or legacy pilot refs)
    3. Existing completed WAV for that speaker in out_dir/voice/
    4. Auto-bootstrap seed via gemini.tts_pro_acting (fallback gemini.tts)
    """
    refs_dir = out_dir / "voice_refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    voice_dir = out_dir / "voice"
    lang_base = _norm_lang(plan.language)

    existing_by_spk: dict[str, Path] = {}
    for shot in plan.shots:
        for li, dl in enumerate(shot.dialogue):
            if dl.speaker and dl.speaker not in existing_by_spk:
                cand = voice_dir / f"{shot.id}_{li:02d}.wav"
                if cand.is_file() and cand.stat().st_size > 1000:
                    existing_by_spk[dl.speaker] = cand

    speaker_refs: dict[str, Path | None] = {}
    speakers = sorted({dl.speaker for s in plan.shots for dl in s.dialogue if dl.speaker})
    for spk in speakers:
        persist_p = refs_dir / f"{spk}.wav"
        # Tier 1: kept native performance
        if spk in keep_refs and keep_refs[spk][1].is_file():
            src = keep_refs[spk][1]
            try:
                if src.resolve() != persist_p.resolve():
                    shutil.copy2(src, persist_p)
                speaker_refs[spk] = persist_p
                continue
            except Exception:
                speaker_refs[spk] = src
                continue
        # Tier 2: persistent / shared / legacy fallback ref
        fb = _pick_fallback_ref(spk, out_dir)
        if fb is not None:
            speaker_refs[spk] = fb
            continue
        # Tier 3: existing completed WAV in voice/
        if spk in existing_by_spk:
            speaker_refs[spk] = existing_by_spk[spk]
            continue
        # Tier 4: auto-bootstrap short seed utterance with Gemini 2.5 Pro acting (or 3.8 Flash fallback)
        ch = bible.character_by_id_or_name(spk)
        voice_name = ch.voice if ch else "Kore"
        style = (ch.voice_style or ch.voice_hint or "natural, warm") if ch else "natural, warm"
        seed_text = _DEFAULT_SEED_LINES.get(lang_base, _DEFAULT_SEED_LINES["en"])
        seed_raw = refs_dir / f"{spk}.seed.raw.wav"
        try:
            try:
                gemini.tts_pro_acting(seed_text, voice=voice_name, style=style, language=plan.language, out_path=seed_raw)
            except Exception:
                gemini.tts(seed_text, voice=voice_name, style=style, out_path=seed_raw, model="gemini-3.8-flash-tts")
            _loudnorm_to_wav(ffmpeg, seed_raw, persist_p, trim_silence=True)
            seed_raw.unlink(missing_ok=True)
            if persist_p.is_file() and persist_p.stat().st_size > 1000:
                print(f"[dialogue] bootstrapped voice ref for {spk} -> {persist_p.name}", flush=True)
                speaker_refs[spk] = persist_p
                continue
        except Exception as exc:
            print(f"[dialogue] WARNING: voice ref bootstrap failed for {spk}: {exc}", flush=True)
        seed_raw.unlink(missing_ok=True)
        speaker_refs[spk] = None
    return speaker_refs


def _raw_filename(shot_id: str, line_index: int, engine: str, *, is_native: bool, attempt: int = 1) -> str:
    if is_native:
        return f"{shot_id}_{line_index:02d}.{engine}.raw.wav"
    return f"{shot_id}_{line_index:02d}.{engine}.a{attempt}.raw.wav"


def _find_cached_raw(
    voice_dir: Path,
    shot_id: str,
    line_index: int,
    engine: str,
    *,
    is_native: bool,
    attempt: int = 1,
) -> Path | None:
    candidates = [_raw_filename(shot_id, line_index, engine, is_native=is_native, attempt=attempt)]
    if engine in ("local_indextts", "indextts"):
        for shared in ("indextts", "local_indextts"):
            fn = _raw_filename(shot_id, line_index, shared, is_native=is_native, attempt=attempt)
            if fn not in candidates:
                candidates.append(fn)
    for fn in candidates:
        p = voice_dir / fn
        if p.is_file() and p.stat().st_size > 1000:
            return p
    return None


def _has_gpu_pytorch_indextts() -> Path | None:
    repo_dir = Path(os.environ.get("ANIME_INDEXTTS_PYTORCH_DIR") or "/content/index-tts")
    if not (repo_dir / "checkpoints" / "config.yaml").is_file():
        return None
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=10,
        )
        if proc.returncode == 0:
            return repo_dir
    except Exception:
        pass
    return None


def _run_pytorch_indextts_batch(
    repo_dir: Path,
    jobs: list[dict[str, Any]],
    *,
    lang: str,
    ffmpeg: str,
) -> dict[str, tuple[bool, str]]:
    """Batch-synthesize using official GPU IndexTeam/IndexTTS-2.5 PyTorch checkout."""
    outcomes: dict[str, tuple[bool, str]] = {}
    if not jobs:
        return outcomes
    with tempfile.TemporaryDirectory(prefix="anime_idx_gpu_") as td:
        tdp = Path(td)
        jobs_json = tdp / "jobs.json"
        results_json = tdp / "results.json"
        script_p = tdp / "run_batch.py"
        norm_jobs: list[dict[str, Any]] = []
        for idx, j in enumerate(jobs):
            nj = dict(j)
            nj["ref_wav"] = str(Path(str(j["ref_wav"])).resolve())
            nj["text"] = display_text(str(j["text"]))
            nj["tmp_wav"] = str((tdp / f"job_{idx:03d}.wav").resolve())
            norm_jobs.append(nj)
        jobs_json.write_text(
            json.dumps({"lang": lang, "jobs": norm_jobs}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        script_p.write_text(
            "import inspect, json, sys, time, traceback\n"
            "from pathlib import Path\n"
            "import torch\n"
            "jobs_p = Path(sys.argv[1])\n"
            "res_p = Path(sys.argv[2])\n"
            "spec = json.loads(jobs_p.read_text(encoding='utf-8'))\n"
            "try:\n"
            "    from indextts.infer_v2_5 import IndexTTS2\n"
            "except Exception:\n"
            "    from indextts.infer_v2 import IndexTTS2\n"
            "init_params = inspect.signature(IndexTTS2.__init__).parameters\n"
            "init_kw = {'cfg_path': 'checkpoints/config.yaml', 'model_dir': 'checkpoints'}\n"
            "has_bf16 = bool(torch.cuda.is_available() and getattr(torch.cuda, 'is_bf16_supported', lambda: False)())\n"
            "if 'use_fp16' in init_params: init_kw['use_fp16'] = True\n"
            "elif 'use_bf16' in init_params: init_kw['use_bf16'] = has_bf16\n"
            "if 'use_cuda_kernel' in init_params: init_kw['use_cuda_kernel'] = False\n"
            "needs_qwen_emo = any((j.get('emotion_prompt') or '').strip() for j in spec['jobs'])\n"
            "if 'use_qwen_emo' in init_params: init_kw['use_qwen_emo'] = needs_qwen_emo\n"
            "print(f'[indextts-gpu] init kwargs={init_kw}', flush=True)\n"
            "t0 = time.perf_counter()\n"
            "tts = IndexTTS2(**init_kw)\n"
            "print(f'[indextts-gpu] model loaded in {time.perf_counter() - t0:.2f}s', flush=True)\n"
            "infer_params = inspect.signature(tts.infer).parameters\n"
            "results = []\n"
            "for j in spec['jobs']:\n"
            "    ts = time.perf_counter()\n"
            "    try:\n"
            "        kw = {'spk_audio_prompt': j['ref_wav'], 'text': j['text'], 'output_path': j['tmp_wav']}\n"
            "        if 'emo_alpha' in infer_params: kw['emo_alpha'] = 0.8\n"
            "        emo = (j.get('emotion_prompt') or '').strip()\n"
            "        if needs_qwen_emo and emo and 'use_emo_text' in infer_params: kw['use_emo_text'] = True\n"
            "        if needs_qwen_emo and emo and 'emo_text' in infer_params: kw['emo_text'] = emo\n"
            "        if 'lang' in infer_params: kw['lang'] = j.get('lang') or spec.get('lang') or 'zh'\n"
            "        if 'use_random' in infer_params: kw['use_random'] = False\n"
            "        tts.infer(**kw)\n"
            "        print(f\"[indextts-gpu] ok {j['id']} in {time.perf_counter() - ts:.2f}s\", flush=True)\n"
            "        results.append({'id': j['id'], 'ok': True, 'out_wav': j['tmp_wav'], 'error': ''})\n"
            "    except Exception as exc:\n"
            "        tb = traceback.format_exc()\n"
            "        print(f\"[indextts-gpu] fail {j['id']}: {exc}\\n{tb[-800:]}\", flush=True)\n"
            "        results.append({'id': j['id'], 'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:400]}'})\n"
            "res_p.write_text(json.dumps({'results': results}, ensure_ascii=False, indent=2), encoding='utf-8')\n",
            encoding="utf-8",
        )
        uv_exe = shutil.which("uv")
        cmd = (
            [uv_exe, "run", "python", "-u", str(script_p), str(jobs_json), str(results_json)]
            if (uv_exe and (repo_dir / ".venv").exists())
            else ["python", "-u", str(script_p), str(jobs_json), str(results_json)]
        )
        proc = subprocess.run(
            cmd,
            cwd=str(repo_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=max(600, 120 * len(norm_jobs)),
        )
        for line in (proc.stdout or "").splitlines():
            if "[indextts-gpu]" in line:
                print(line, flush=True)
        if proc.returncode != 0 or not results_json.is_file():
            err = f"gpu_indextts_failed({proc.returncode}): {(proc.stderr or proc.stdout or '')[-600:]}"
            print(f"[dialogue] WARNING: {err}", flush=True)
            for j in jobs:
                outcomes[j["id"]] = (False, err)
            return outcomes
        raw_res = json.loads(results_json.read_text(encoding="utf-8"))
        by_id = {str(r["id"]): r for r in raw_res.get("results") or []}
        for j in jobs:
            row = by_id.get(j["id"])
            if not row or not row.get("ok"):
                err_msg = str((row or {}).get("error") or "missing_result")
                print(f"[dialogue] WARNING: IndexTTS-2.5 GPU job {j['id']} failed: {err_msg}", flush=True)
                outcomes[j["id"]] = (False, err_msg)
                continue
            try:
                _convert_raw_48k_headroom(Path(row["out_wav"]), Path(j["raw_out"]), ffmpeg, gain_db=-1.0)
                outcomes[j["id"]] = (True, "indextts-2.5-gpu")
            except Exception as exc:
                print(f"[dialogue] WARNING: IndexTTS-2.5 GPU convert failed for {j['id']}: {exc}", flush=True)
                outcomes[j["id"]] = (False, str(exc)[:300])
    return outcomes


def _run_local_indextts_batch(
    jobs: list[dict[str, Any]],
    *,
    lang: str,
    ffmpeg: str,
    threads: int = 8,
    quant: str = "fp16",
) -> dict[str, tuple[bool, str]]:
    """Run one batch synthesis process for IndexTTS-2.5 (GPU PyTorch if present, else MNN CPU).

    Each job dict expects: ``id``, ``text``, ``ref_wav``, ``raw_out``, optional ``emotion_prompt``, ``lang``.
    Returns mapping ``{id: (ok, engine_tag_or_error)}``.
    """
    outcomes: dict[str, tuple[bool, str]] = {}
    if not jobs:
        return outcomes

    gpu_repo = _has_gpu_pytorch_indextts()
    if gpu_repo is not None:
        print(f"[dialogue] running IndexTTS-2.5 GPU batch ({len(jobs)} jobs) via {gpu_repo}", flush=True)
        return _run_pytorch_indextts_batch(gpu_repo, jobs, lang=lang, ffmpeg=ffmpeg)

    from .colab_api import colab_api_ready, run_colab_tts_batch_jobs

    remaining_jobs = jobs
    if colab_api_ready():
        colab_gpu = (os.environ.get("ANIME_COLAB_GPU") or "T4").strip() or "T4"
        print(f"[dialogue] offloading IndexTTS-2.5 batch ({len(jobs)} jobs) to Colab GPU ({colab_gpu})", flush=True)
        colab_res = run_colab_tts_batch_jobs(jobs, lang=lang, ffmpeg=ffmpeg, gpu=colab_gpu)
        outcomes.update(colab_res)
        remaining_jobs = [j for j in jobs if not (outcomes.get(str(j["id"])) or (False, ""))[0]]
        if not remaining_jobs:
            return outcomes
        print(
            f"[dialogue] {len(remaining_jobs)}/{len(jobs)} jobs failed on Colab GPU; falling back to local MNN CPU",
            flush=True,
        )

    batch_script = Path(__file__).with_name("mnn_tts_batch.py")
    norm_lang = _norm_lang(lang)
    with tempfile.TemporaryDirectory(prefix="anime_mnn_batch_") as td:
        tdp = Path(td)
        jobs_json = tdp / "jobs.json"
        results_json = tdp / "jobs.json.results.json"
        payload_jobs = []
        for j in remaining_jobs:
            payload_jobs.append({
                "id": str(j["id"]),
                "text": display_text(str(j["text"])),
                "lang": _norm_lang(str(j.get("lang") or norm_lang)),
                "ref_wav": str(j["ref_wav"]),
                "out_wav": str(tdp / f"{j['id']}.wav"),
            })
        jobs_json.write_text(
            json.dumps({"quant": quant, "threads": int(threads), "jobs": payload_jobs}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if importlib.util.find_spec("index_tts_2_5_mnn") is not None:
            cmd = [sys.executable, str(batch_script), "--jobs", str(jobs_json)]
        else:
            uv_exe = shutil.which("uv")
            if not uv_exe:
                err = "uv not found and index_tts_2_5_mnn not installed"
                for j in remaining_jobs:
                    outcomes[str(j["id"])] = (False, err)
                return outcomes
            cmd = [
                uv_exe, "run", "--with", "index-tts-2.5-mnn", "--with", "soundfile",
                "python", str(batch_script), "--jobs", str(jobs_json),
            ]
        print(f"[dialogue] running IndexTTS-2.5 MNN single-process batch ({len(remaining_jobs)} jobs, lang={norm_lang})", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=max(600, 180 * len(remaining_jobs)),
            )
        except Exception as exc:
            err = f"mnn_batch_exec_error:{exc}"
            for j in remaining_jobs:
                outcomes[str(j["id"])] = (False, err)
            return outcomes
        if proc.returncode != 0 or not results_json.is_file():
            err = f"mnn_batch_failed({proc.returncode}): {(proc.stderr or proc.stdout or '')[-500:]}"
            print(f"[dialogue] WARNING: {err}", flush=True)
            for j in remaining_jobs:
                outcomes[str(j["id"])] = (False, err)
            return outcomes
        raw_res = json.loads(results_json.read_text(encoding="utf-8"))
        by_id = {str(r["id"]): r for r in raw_res.get("results") or []}
        for j in remaining_jobs:
            jid = str(j["id"])
            row = by_id.get(jid)
            if not row or not row.get("ok"):
                outcomes[jid] = (False, str((row or {}).get("error") or "missing_result"))
                continue
            try:
                _convert_raw_48k_headroom(Path(row["out_wav"]), Path(j["raw_out"]), ffmpeg, gain_db=-1.0)
                outcomes[jid] = (True, "indextts-2.5-mnn")
            except Exception as exc:
                outcomes[jid] = (False, str(exc)[:300])
    return outcomes


def _synth_local_indextts(
    text: str,
    *,
    ref_wav: Path,
    raw_out: Path,
    ffmpeg: str,
    lang: str = "zh",
    threads: int = 8,
    emotion_prompt: str = "",
) -> str:
    """Single-line convenience wrapper around the single-process batch worker; returns engine tag."""
    res = _run_local_indextts_batch(
        [{
            "id": "single",
            "text": text,
            "ref_wav": str(ref_wav),
            "raw_out": str(raw_out),
            "lang": lang,
            "emotion_prompt": emotion_prompt,
        }],
        lang=lang,
        ffmpeg=ffmpeg,
        threads=threads,
    )
    ok, info = res.get("single", (False, "no_result"))
    if not ok:
        raise RuntimeError(f"index-tts-2.5 failed: {info}")
    return info


def _fal_available(fal_tts: FalTTS) -> bool:
    if getattr(fal_tts, "_subscribe_fn", None) is not None:
        return True
    return bool(os.environ.get("FAL_KEY") or get_setting("FAL_KEY", ""))


def _synth_with_engine(
    *,
    engine: str,
    line: DialogueLine,
    bible: Bible,
    ref_wav: Path | None,
    raw_out: Path,
    fal_tts: FalTTS,
    gemini: GeminiClient,
    ffmpeg: str,
    language: str = "zh",
) -> str:
    """Synthesize raw WAV using chosen engine; returns engine tag."""
    eng = _normalize_engine(engine)
    ch = bible.character_by_id_or_name(line.speaker)
    style = (line.style or "").strip()
    if eng in ("siliconflow_cosyvoice", "siliconflow_moss"):
        from .siliconflow_tts import COSYVOICE2_MODEL, MOSS_TTSD_MODEL, synthesize_siliconflow

        sf_model = COSYVOICE2_MODEL if eng == "siliconflow_cosyvoice" else MOSS_TTSD_MODEL
        tag = "sf-cosyvoice2" if eng == "siliconflow_cosyvoice" else "sf-moss-ttsd"
        if raw_out.is_file() and raw_out.stat().st_size > 1000:
            return tag
        spend_p = raw_out.parent.parent / "siliconflow_spend.json"
        synthesize_siliconflow(
            line.text,
            model=sf_model,
            speaker=line.speaker,
            ref_wav=ref_wav if (eng == "siliconflow_cosyvoice" and ref_wav and ref_wav.is_file()) else None,
            out_path=raw_out,
            spend_path=spend_p,
            ffmpeg=ffmpeg,
        )
        return tag
    if eng == "local_indextts":
        if raw_out.is_file() and raw_out.stat().st_size > 1000:
            return "indextts-2.5-gpu" if _has_gpu_pytorch_indextts() is not None else "indextts-2.5-mnn"
        if ref_wav is None or not ref_wav.is_file():
            raise RuntimeError(f"No timbre reference WAV available for speaker {line.speaker}")
        return _synth_local_indextts(
            line.text,
            ref_wav=ref_wav,
            raw_out=raw_out,
            ffmpeg=ffmpeg,
            lang=language,
            emotion_prompt=style,
        )
    if eng == "indextts":
        if raw_out.is_file() and raw_out.stat().st_size > 1000:
            return "indextts-2"
        if ref_wav is None or not ref_wav.is_file():
            raise RuntimeError(f"No timbre reference WAV available for speaker {line.speaker}")
        if not _fal_available(fal_tts):
            raise RuntimeError("FAL_KEY not configured for fal IndexTTS-2")
        fal_tts.indextts(line.text, ref_wav=ref_wav, emotion_prompt=style, out_path=raw_out, ffmpeg=ffmpeg)
        return "indextts-2"
    if eng == "minimax":
        vid = _pick_minimax_voice(line.speaker, bible, language)
        if raw_out.is_file() and raw_out.stat().st_size > 1000:
            return f"minimax:{vid}"
        if not _fal_available(fal_tts):
            raise RuntimeError("FAL_KEY not configured for MiniMax Speech-02 HD")
        fal_tts.minimax(line.text, voice_id=vid, emotion=map_emotion(style), out_path=raw_out, ffmpeg=ffmpeg)
        return f"minimax:{vid}"
    if eng == "gemini_25_pro":
        if raw_out.is_file() and raw_out.stat().st_size > 1000:
            return "gemini-2.5-pro-preview-tts"
        cleaned, _lead = clean_tts_text(line.text)
        voice_name = ch.voice if ch else "Kore"
        tmp_raw = raw_out.with_suffix(".g25.tmp.wav")
        gemini.tts_pro_acting(cleaned, voice=voice_name, style=style, language=language, out_path=tmp_raw)
        _convert_raw_48k_headroom(tmp_raw, raw_out, ffmpeg, gain_db=-1.0)
        tmp_raw.unlink(missing_ok=True)
        return "gemini-2.5-pro-preview-tts"
    # gemini_38
    if raw_out.is_file() and raw_out.stat().st_size > 1000:
        return "gemini-3.8-flash-tts"
    cleaned, _lead = clean_tts_text(line.text)
    voice_name = ch.voice if ch else "Kore"
    tmp_raw = raw_out.with_suffix(".g38.tmp.wav")
    gemini.tts(cleaned, voice=voice_name, style=style, out_path=tmp_raw, model="gemini-3.8-flash-tts")
    _convert_raw_48k_headroom(tmp_raw, raw_out, ffmpeg, gain_db=-1.0)
    tmp_raw.unlink(missing_ok=True)
    return gemini.last_tts_model or "gemini-3.8-flash-tts"


def _synth_with_fallback(
    *,
    primary_engine: str,
    shot_id: str,
    line_index: int,
    is_native: bool,
    attempt: int = 1,
    voice_dir: Path,
    line: DialogueLine,
    bible: Bible,
    ref_wav: Path | None,
    fal_tts: FalTTS,
    gemini: GeminiClient,
    ffmpeg: str,
    language: str,
    skip_engines: set[str] | None = None,
) -> tuple[Path, str]:
    """Synthesize using primary_engine then strictly ranked TTS_FALLBACK_ORDER.

    Never falls back to Edge TTS or Gemini 2.5 Flash.
    """
    primary = _normalize_engine(primary_engine)
    candidates = [primary, *[e for e in TTS_FALLBACK_ORDER if e != primary]]
    skipped = skip_engines or set()
    errors: list[str] = []
    for eng in candidates:
        if eng in skipped:
            continue
        cached = _find_cached_raw(voice_dir, shot_id, line_index, eng, is_native=is_native, attempt=attempt)
        if cached is not None:
            tag = (
                "indextts-2.5-mnn"
                if eng == "local_indextts"
                else "indextts-2"
                if eng == "indextts"
                else "gemini-3.8-flash-tts"
                if eng == "gemini_38"
                else f"minimax:{_pick_minimax_voice(line.speaker, bible, language)}"
                if eng == "minimax"
                else "gemini-2.5-pro-preview-tts"
                if eng == "gemini_25_pro"
                else eng
            )
            return cached, tag
        if eng in ("local_indextts", "indextts") and (ref_wav is None or not ref_wav.is_file()):
            errors.append(f"{eng}:missing_ref")
            continue
        if eng in ("indextts", "minimax") and not _fal_available(fal_tts):
            errors.append(f"{eng}:no_fal_key")
            continue
        raw_out = voice_dir / _raw_filename(shot_id, line_index, eng, is_native=is_native, attempt=attempt)
        try:
            tag = _synth_with_engine(
                engine=eng,
                line=line,
                bible=bible,
                ref_wav=ref_wav,
                raw_out=raw_out,
                fal_tts=fal_tts,
                gemini=gemini,
                ffmpeg=ffmpeg,
                language=language,
            )
            if eng != primary:
                print(f"[dialogue] fallback {shot_id}:{line_index} {primary} -> {eng} ({tag})", flush=True)
            return raw_out, tag
        except Exception as exc:
            errors.append(f"{eng}:{str(exc)[:180]}")
            print(f"[dialogue] WARNING: {eng} failed on {shot_id}:{line_index}: {exc}", flush=True)
            continue
    raise RuntimeError(f"All TTS engines failed on {shot_id}:{line_index}: {'; '.join(errors)}")


def _load_chosen_engine(out_dir: Path, explicit: str | None) -> str:
    if explicit:
        return _normalize_engine(explicit)
    cfg_p = out_dir / "voice_engine.json"
    if cfg_p.is_file():
        try:
            data = json.loads(cfg_p.read_text(encoding="utf-8"))
            eng = _normalize_engine(str(data.get("engine") or ""))
            if eng in (*TTS_FALLBACK_ORDER, "siliconflow_cosyvoice", "siliconflow_moss"):
                return eng
        except Exception:
            pass
    return "local_indextts"


def process_dialogue(
    *,
    plan: ShotPlan,
    bible: Bible,
    state: StateStore,
    out_dir: Path,
    ffmpeg: str,
    engine: str | None = None,
    fal_tts: FalTTS | None = None,
    gemini: GeminiClient | None = None,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    stems_dir = out_dir / "stems_native"
    raw_dir = stems_dir / "raw"
    voice_dir = out_dir / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    stems_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    chosen_engine = _load_chosen_engine(out_dir, engine)
    fal = fal_tts or FalTTS(out_dir / "fal_spend.json")
    gm = gemini or GeminiClient()
    target_lang = _norm_lang(plan.language)

    # 1. Extract and demucs native audio for EVERY shot with a real clip (degrade gracefully if demucs absent).
    vocals_by_shot: dict[str, Path] = {}
    accomp_by_shot: dict[str, Path] = {}
    clip_dur_by_shot: dict[str, float] = {}
    for shot in plan.shots:
        rec = state.get(f"clip:{shot.id}")
        if not rec or rec.status != "done" or not rec.local_path or not Path(rec.local_path).is_file():
            continue
        clip_p = Path(rec.local_path)
        clip_dur = _probe_media_duration(ffmpeg, clip_p) or shot.duration_s
        clip_dur_by_shot[shot.id] = clip_dur
        raw_wav = raw_dir / f"{shot.id}.wav"
        if not _extract_native_window(clip_p, raw_wav, trim_head_s=shot.trim_head_s, duration_s=shot.duration_s, ffmpeg=ffmpeg):
            continue
        try:
            voc_p, acc_p = separate_vocals(raw_wav, stems_dir, fal_tts=fal if _fal_available(fal) else None, ffmpeg=ffmpeg)
            vocals_by_shot[shot.id] = voc_p
            accomp_by_shot[shot.id] = acc_p
        except Exception as exc:
            print(f"[dialogue] WARNING: vocal separation skipped on {shot.id}: {exc}", flush=True)

    # 2. Evaluate native_dialogue shots first (VAD + ASR + keep/redub/retry).
    keep_refs: dict[str, tuple[float, Path]] = {}
    pending_native: list[dict[str, Any]] = []
    report_rows: list[dict[str, Any]] = []
    no_native_count = 0

    for shot in plan.shots:
        if not (shot.native_dialogue and shot.dialogue):
            continue
        voc_p = vocals_by_shot.get(shot.id)
        segs = vad_segments(voc_p, ffmpeg=ffmpeg) if voc_p else []
        if segs:
            span_start, span_end = segs[0][0], segs[-1][1]
            speech_s = round(sum(e - s for s, e in segs), 3)
        else:
            span_start, span_end, speech_s = 0.0, 0.0, 0.0

        line = shot.dialogue[0]
        lang = ""
        hyp = ""
        ratio = 0.0
        if voc_p and speech_s >= 0.4:
            try:
                asr = transcribe(voc_p, ffmpeg=ffmpeg)
                lang = asr.get("lang", "")
                hyp = asr.get("text", "")
                ratio = text_ratio(display_text(line.text), hyp)
            except Exception as exc:
                print(f"[dialogue] WARNING: ASR failed on {shot.id}: {exc}; treating as redub", flush=True)
        decision = decide_native(lang, ratio, speech_s, target_lang=target_lang)
        print(
            f"[dialogue] native {shot.id}: speech={speech_s:.2f}s [{span_start:.2f}-{span_end:.2f}] "
            f"target={target_lang} lang={lang!r} ratio={ratio:.3f} decision={decision} hyp={hyp!r}",
            flush=True,
        )

        # Ensure shot duration comfortably covers detected speech end when clip allows.
        if speech_s >= 0.4 and shot.id in clip_dur_by_shot:
            max_avail = max(shot.duration_s, clip_dur_by_shot[shot.id] - shot.trim_head_s)
            needed = round(span_end + 0.4, 2)
            if needed > shot.duration_s:
                shot.duration_s = round(min(needed, max_avail), 2)

        wav_dst = voice_dir / f"{shot.id}_00.wav"
        if decision == "keep" and voc_p is not None:
            pad_start = max(0.0, span_start - 0.12)
            pad_end = min(shot.duration_s, span_end + 0.12)
            _cut_loudnorm(voc_p, wav_dst, start_s=pad_start, end_s=pad_end, ffmpeg=ffmpeg)
            dur = round(probe_audio_duration(wav_dst, ffmpeg), 3)
            line.audio_path = str(wav_dst)
            line.duration_s = dur
            line.start_offset_s = round(pad_start, 3)
            line.vo = False
            line.voice_engine = "veo-native"
            state.put(f"voice:{shot.id}:0", AssetRecord(status="done", local_path=str(wav_dst), model="veo-native"))
            prev_best = keep_refs.get(line.speaker)
            if prev_best is None or ratio > prev_best[0]:
                keep_refs[line.speaker] = (ratio, wav_dst)
            report_rows.append({
                "shot_id": shot.id,
                "speaker": line.speaker,
                "kind": "native",
                "decision": "keep",
                "engine": "veo-native",
                "lang": lang,
                "ratio": ratio,
                "hyp": hyp,
                "span_s": [span_start, span_end],
                "tempo": 1.0,
                "start_offset_s": line.start_offset_s,
                "duration_s": dur,
                "text": line.text,
                "wav_path": str(wav_dst),
            })
        else:
            if decision == "retry":
                no_native_count += 1
            pending_native.append({
                "shot": shot,
                "line": line,
                "decision": decision,
                "lang": lang,
                "ratio": ratio,
                "hyp": hyp,
                "span_start": span_start,
                "span_end": span_end,
            })

    # 3. 4-tier speaker timbre references (native keep -> persistent/shared -> existing -> Gemini bootstrap).
    speaker_refs = _resolve_speaker_refs(
        plan=plan,
        bible=bible,
        out_dir=out_dir,
        keep_refs=keep_refs,
        gemini=gm,
        ffmpeg=ffmpeg,
    )
    print(
        f"[dialogue] chosen_engine={chosen_engine} lang={target_lang} "
        f"speaker_refs={ {k: str(v) if v else None for k, v in speaker_refs.items()} }",
        flush=True,
    )

    # 4. Single-process batch pass for local IndexTTS-2.5 (covers all uncached native redubs + offscreen/VO attempt 1).
    batch_results: dict[str, tuple[bool, str]] = {}
    if chosen_engine == "local_indextts":
        batch_jobs: list[dict[str, Any]] = []
        for item in pending_native:
            shot = item["shot"]
            line = item["line"]
            ref_wav = speaker_refs.get(line.speaker)
            if ref_wav is None or not ref_wav.is_file():
                continue
            if _find_cached_raw(voice_dir, shot.id, 0, "local_indextts", is_native=True) is not None:
                continue
            raw_out = voice_dir / _raw_filename(shot.id, 0, "local_indextts", is_native=True)
            batch_jobs.append({
                "id": f"nat:{shot.id}:0",
                "text": line.text,
                "lang": target_lang,
                "ref_wav": str(ref_wav),
                "raw_out": str(raw_out),
                "emotion_prompt": (line.style or "").strip(),
            })
        for shot in plan.shots:
            if shot.native_dialogue:
                continue
            for li, line in enumerate(shot.dialogue):
                ref_wav = speaker_refs.get(line.speaker)
                if ref_wav is None or not ref_wav.is_file():
                    continue
                if _find_cached_raw(voice_dir, shot.id, li, "local_indextts", is_native=False, attempt=1) is not None:
                    continue
                raw_out = voice_dir / _raw_filename(shot.id, li, "local_indextts", is_native=False, attempt=1)
                batch_jobs.append({
                    "id": f"off:{shot.id}:{li}:a1",
                    "text": line.text,
                    "lang": target_lang,
                    "ref_wav": str(ref_wav),
                    "raw_out": str(raw_out),
                    "emotion_prompt": (line.style or "").strip(),
                })
        if batch_jobs:
            batch_results = _run_local_indextts_batch(batch_jobs, lang=target_lang, ffmpeg=ffmpeg)

    # 5. Finalize deferred native redubs / no-native retries.
    for item in pending_native:
        shot = item["shot"]
        line = item["line"]
        wav_dst = voice_dir / f"{shot.id}_00.wav"
        bid = f"nat:{shot.id}:0"
        skip_eng: set[str] = set()
        if chosen_engine == "local_indextts" and bid in batch_results and not batch_results[bid][0]:
            skip_eng.add("local_indextts")
        raw_out, eng_tag = _synth_with_fallback(
            primary_engine=chosen_engine,
            shot_id=shot.id,
            line_index=0,
            is_native=True,
            voice_dir=voice_dir,
            line=line,
            bible=bible,
            ref_wav=speaker_refs.get(line.speaker),
            fal_tts=fal,
            gemini=gm,
            ffmpeg=ffmpeg,
            language=target_lang,
            skip_engines=skip_eng,
        )
        if chosen_engine == "local_indextts" and bid in batch_results and batch_results[bid][0]:
            eng_tag = batch_results[bid][1]
        if item["decision"] == "redub":
            target_dur = max(0.4, item["span_end"] - item["span_start"])
            tempo = time_fit(raw_out, wav_dst, target_dur, ffmpeg, extra_af="aecho=0.8:0.6:30|47:0.12|0.08")
            line.start_offset_s = round(max(0.0, item["span_start"]), 3)
            line.voice_engine = f"{eng_tag}-redub"
            dec_label = "redub"
        else:
            _loudnorm_to_wav(ffmpeg, raw_out, wav_dst, trim_silence=False)
            tempo = 1.0
            line.start_offset_s = 0.3
            line.voice_engine = f"{eng_tag}-no-native"
            dec_label = "no_native_speech"
        dur = round(probe_audio_duration(wav_dst, ffmpeg), 3)
        line.audio_path = str(wav_dst)
        line.duration_s = dur
        line.vo = False
        state.put(f"voice:{shot.id}:0", AssetRecord(status="done", local_path=str(wav_dst), model=line.voice_engine))
        report_rows.append({
            "shot_id": shot.id,
            "speaker": line.speaker,
            "kind": "native",
            "decision": dec_label,
            "engine": line.voice_engine,
            "lang": item["lang"],
            "ratio": item["ratio"],
            "hyp": item["hyp"],
            "span_s": [item["span_start"], item["span_end"]],
            "tempo": tempo,
            "start_offset_s": line.start_offset_s,
            "duration_s": dur,
            "text": line.text,
            "wav_path": str(wav_dst),
        })

    # 6. Off-screen dubs & VO lines (reuse batch output for attempt 1 + duration-cap check w/ 1 retry).
    for shot in plan.shots:
        if shot.native_dialogue:
            continue
        for li, line in enumerate(shot.dialogue):
            wav_dst = voice_dir / f"{shot.id}_{li:02d}.wav"
            cleaned, lead_pause_s = clean_tts_text(line.text)
            cap = _max_expected_duration(cleaned, lead_pause_s, language=target_lang)
            best: tuple[Path, float, str] | None = None
            max_attempts = 2 if chosen_engine != "local_indextts" else 1
            bid = f"off:{shot.id}:{li}:a1"
            for attempt in range(1, max_attempts + 1):
                skip_eng = set()
                if attempt == 1 and chosen_engine == "local_indextts" and bid in batch_results and not batch_results[bid][0]:
                    skip_eng.add("local_indextts")
                raw_out, eng_tag = _synth_with_fallback(
                    primary_engine=chosen_engine,
                    shot_id=shot.id,
                    line_index=li,
                    is_native=False,
                    attempt=attempt,
                    voice_dir=voice_dir,
                    line=line,
                    bible=bible,
                    ref_wav=speaker_refs.get(line.speaker),
                    fal_tts=fal,
                    gemini=gm,
                    ffmpeg=ffmpeg,
                    language=target_lang,
                    skip_engines=skip_eng,
                )
                if attempt == 1 and chosen_engine == "local_indextts" and bid in batch_results and batch_results[bid][0]:
                    eng_tag = batch_results[bid][1]
                cand_out = voice_dir / f"{shot.id}_{li:02d}.cand.a{attempt}.wav"
                _loudnorm_to_wav(ffmpeg, raw_out, cand_out, trim_silence=True, lead_pause_s=lead_pause_s)
                d = probe_audio_duration(cand_out, ffmpeg)
                if best is None or d < best[1]:
                    best = (cand_out, d, eng_tag)
                if d <= cap:
                    break
            assert best is not None
            best[0].replace(wav_dst)
            dur = round(best[1], 3)
            line.audio_path = str(wav_dst)
            line.duration_s = dur
            line.voice_engine = best[2]
            state.put(f"voice:{shot.id}:{li}", AssetRecord(status="done", local_path=str(wav_dst), model=best[2]))
            report_rows.append({
                "shot_id": shot.id,
                "speaker": line.speaker,
                "kind": "vo" if line.vo else "offscreen",
                "decision": "tts",
                "engine": best[2],
                "lang": target_lang,
                "ratio": None,
                "hyp": "",
                "span_s": None,
                "tempo": 1.0,
                "start_offset_s": line.start_offset_s,
                "duration_s": dur,
                "max_duration_s": cap,
                "text": line.text,
                "wav_path": str(wav_dst),
            })

    summary = {
        "engine": chosen_engine,
        "language": target_lang,
        "fallback_order": list(TTS_FALLBACK_ORDER),
        "line_count": len(report_rows),
        "native_kept": sum(1 for r in report_rows if r["decision"] == "keep"),
        "native_redubbed": sum(1 for r in report_rows if r["decision"] == "redub"),
        "no_native_speech": no_native_count,
        "fal_spent_usd": fal.spent_usd,
        "native_accomp_count": len(accomp_by_shot),
        "speaker_refs": {k: str(v) if v else None for k, v in speaker_refs.items()},
        "lines": report_rows,
    }
    print(
        f"[dialogue] summary: engine={chosen_engine} lang={target_lang} total={summary['line_count']} "
        f"kept={summary['native_kept']} redub={summary['native_redubbed']} no_native={no_native_count} "
        f"fal_usd=${summary['fal_spent_usd']:.2f}",
        flush=True,
    )
    return summary
