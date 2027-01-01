"""Standalone single-process batch worker for torch-free `index-tts-2.5-mnn`.

Zero relative imports so it can be invoked via either:
  uv run --with index-tts-2.5-mnn --with soundfile python mnn_tts_batch.py --jobs jobs.json
or directly with `sys.executable` when `index_tts_2_5_mnn` is already installed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

SUPPORTED_MNN_LANGS = {"zh", "en", "ja", "yue"}


def normalize_mnn_lang(lang: str) -> str:
    raw = (lang or "zh").strip().lower().replace("_", "-")
    base = raw.split("-", 1)[0]
    if base in ("zh", "cmn"):
        return "zh"
    if base == "yue":
        return "yue"
    if base in ("jp", "ja"):
        return "ja"
    if base == "en":
        return "en"
    return base


def _write_results(path: Path, results: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    payload = {**meta, "results": results}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Single-process batch TTS using index-tts-2.5-mnn")
    parser.add_argument("--jobs", required=True, help="Path to batch jobs JSON")
    args = parser.parse_args(argv)

    jobs_path = Path(args.jobs)
    results_path = jobs_path.with_name(jobs_path.name + ".results.json")
    spec = json.loads(jobs_path.read_text(encoding="utf-8-sig"))
    quant = str(spec.get("quant") or "fp16")
    threads = max(1, int(spec.get("threads") or 8))
    jobs: list[dict[str, Any]] = list(spec.get("jobs") or [])

    if not jobs:
        _write_results(results_path, [], {"quant": quant, "threads": threads, "load_s": 0.0, "clone_times_s": {}})
        return 0

    results_by_id: dict[str, dict[str, Any]] = {}
    runnable: list[tuple[dict[str, Any], str]] = []
    for job in jobs:
        jid = str(job["id"])
        norm_lang = normalize_mnn_lang(str(job.get("lang") or "zh"))
        if norm_lang not in SUPPORTED_MNN_LANGS:
            results_by_id[jid] = {
                "id": jid,
                "ok": False,
                "error": f"unsupported_lang:{norm_lang}",
            }
            continue
        ref_p = Path(str(job.get("ref_wav") or ""))
        if not ref_p.is_file() or ref_p.stat().st_size <= 1000:
            results_by_id[jid] = {
                "id": jid,
                "ok": False,
                "error": f"missing_ref:{ref_p}",
            }
            continue
        runnable.append((job, norm_lang))

    if not runnable:
        ordered = [results_by_id[str(j["id"])] for j in jobs]
        _write_results(results_path, ordered, {"quant": quant, "threads": threads, "load_s": 0.0, "clone_times_s": {}})
        return 0

    import soundfile as sf
    from index_tts_2_5_mnn import IndexTTS

    t0 = time.perf_counter()
    tts = IndexTTS(quant=quant, threads=threads, use_normalization=True)
    load_s = round(time.perf_counter() - t0, 3)
    sr = int(getattr(tts, "sample_rate", 22050))
    print(f"[mnn_batch] loaded IndexTTS(quant={quant!r}, threads={threads}) in {load_s:.2f}s (sr={sr})", flush=True)

    spk_cache: dict[str, Any] = {}
    clone_times: dict[str, float] = {}
    for job, _lang in runnable:
        ref_key = str(Path(str(job["ref_wav"])).resolve())
        if ref_key in spk_cache:
            continue
        tc = time.perf_counter()
        try:
            spk_cache[ref_key] = tts.build_speaker(ref_key)
            ct = round(time.perf_counter() - tc, 3)
            clone_times[ref_key] = ct
            print(f"[mnn_batch] build_speaker({Path(ref_key).name}) in {ct:.2f}s", flush=True)
        except Exception as exc:
            spk_cache[ref_key] = exc
            print(f"[mnn_batch] ERROR build_speaker({Path(ref_key).name}): {exc}", flush=True)

    for job, norm_lang in runnable:
        jid = str(job["id"])
        ref_key = str(Path(str(job["ref_wav"])).resolve())
        spk_ctx = spk_cache.get(ref_key)
        if isinstance(spk_ctx, Exception) or spk_ctx is None:
            results_by_id[jid] = {
                "id": jid,
                "ok": False,
                "error": f"build_speaker_failed:{spk_ctx}",
            }
            continue
        out_p = Path(str(job["out_wav"]))
        out_p.parent.mkdir(parents=True, exist_ok=True)
        text = str(job.get("text") or "").strip()
        try:
            ts = time.perf_counter()
            pcm = tts.synthesize(text, lang=norm_lang, spk=spk_ctx)
            synth_s = round(time.perf_counter() - ts, 3)
            sf.write(str(out_p), pcm, sr, subtype="PCM_16")
            audio_s = round(len(pcm) / float(sr), 3) if sr > 0 else 0.0
            rtf = round(synth_s / audio_s, 3) if audio_s > 0 else 0.0
            print(f"[mnn_batch] {jid} ({norm_lang}): audio={audio_s:.2f}s synth={synth_s:.2f}s RTF={rtf:.2f}x", flush=True)
            results_by_id[jid] = {
                "id": jid,
                "ok": True,
                "out_wav": str(out_p),
                "sr": sr,
                "audio_s": audio_s,
                "synth_s": synth_s,
                "rtf": rtf,
                "error": "",
            }
        except Exception as exc:
            print(f"[mnn_batch] ERROR {jid}: {exc}", flush=True)
            results_by_id[jid] = {
                "id": jid,
                "ok": False,
                "error": str(exc)[:500],
            }

    ordered = [results_by_id[str(j["id"])] for j in jobs]
    _write_results(
        results_path,
        ordered,
        {"quant": quant, "threads": threads, "load_s": load_s, "clone_times_s": clone_times},
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
