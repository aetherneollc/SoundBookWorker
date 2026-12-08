#!/usr/bin/env python3
"""The music of a world, recorded once and kept.

    python asset_pipeline/make_music.py [set ...] [--only CUE] [--plan] [--budget USD]

asset_pipeline/music/sets.json describes each set's cues in words (calm, tension, battle, chase,
aftermath). For every cue this asks the music model for a recording, looks it over (long enough,
not mostly silence, not a whisper), brings it to one loudness, and stores it as
library/music/<set>/<cue>.ogg with an entry in library/music/music.json. Films are scored from
those files by godot_pixel/music.py; the model is never called while a film is made.

Everything paid for stays in asset_pipeline/.cache, so running this again costs nothing.
--plan lists the cues and what the missing ones would cost without spending.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(ROOT))

from providers import fal_audio, fal_client  # noqa: E402
from render_night_stop import find_ffmpeg  # noqa: E402

SETS = PIPELINE / "music" / "sets.json"
CACHE = PIPELINE / ".cache" / "music"
LIBRARY = ROOT / "library" / "music"
RATE = 48_000
LOUDNESS_DB = -20.0          # RMS every cue is brought to; the film's mix sets the level from there
PEAK = 0.89


def decode(path: Path, ffmpeg: str) -> np.ndarray:
    """Any audio file as float32 stereo at 48 kHz, shape (samples, 2)."""
    raw = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-ac", "2",
                          "-ar", str(RATE), "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0


def levels(sound: np.ndarray, window_s: float = 0.4) -> np.ndarray:
    """RMS of each window, in dB."""
    size = int(RATE * window_s)
    count = len(sound) // size
    if not count:
        return np.array([-120.0])
    blocks = sound[:count * size].reshape(count, size, -1)
    return 20.0 * np.log10(np.sqrt((blocks ** 2).mean(axis=(1, 2))) + 1e-9)


def trimmed(sound: np.ndarray) -> np.ndarray:
    """Without the silence a model leaves before the first note and after the last."""
    loud = np.nonzero(levels(sound, 0.1) > -48.0)[0]
    if not len(loud):
        return sound
    size = int(RATE * 0.1)
    return sound[max(0, loud[0] * size):min(len(sound), (loud[-1] + 1) * size)]


def onsets_per_second(sound: np.ndarray) -> float:
    """How busy the piece is: note and drum attacks a second, from the rise in its spectrum."""
    mono = sound.mean(axis=1)[::4]                       # 12 kHz is plenty for attacks
    size, hop = 512, 256
    count = (len(mono) - size) // hop
    if count < 8:
        return 0.0
    window = np.hanning(size)
    frames = np.lib.stride_tricks.sliding_window_view(mono, size)[::hop][:count] * window
    spectrum = np.abs(np.fft.rfft(frames, axis=1))
    rise = np.clip(spectrum[1:] - spectrum[:-1], 0.0, None).sum(axis=1)
    floor = float(np.median(rise)) * 1.8 + 1e-6
    peaks = (rise[1:-1] > floor) & (rise[1:-1] >= rise[:-2]) & (rise[1:-1] > rise[2:])
    return round(float(peaks.sum()) / (len(mono) / (RATE / 4)), 2)


def problems(sound: np.ndarray, asked_s: int) -> list[str]:
    found = []
    seconds = len(sound) / RATE
    if seconds < 0.6 * asked_s:
        found.append(f"only {seconds:.0f} s of the {asked_s} s asked for")
    quiet = float((levels(sound) < -45.0).mean())
    if quiet > 0.25:
        found.append(f"{quiet:.0%} of it is silence")
    overall = 20.0 * np.log10(float(np.sqrt((sound ** 2).mean())) + 1e-9)
    if overall < -40.0:
        found.append(f"it is a whisper ({overall:.0f} dB)")
    return found


def levelled(sound: np.ndarray) -> np.ndarray:
    """At LOUDNESS_DB, with peaks rounded off under PEAK rather than clipped."""
    rms = float(np.sqrt((sound ** 2).mean())) + 1e-9
    out = sound * (10.0 ** (LOUDNESS_DB / 20.0) / rms)
    return np.tanh(out / PEAK) * PEAK


def encode(sound: np.ndarray, out: Path, ffmpeg: str) -> None:
    data = (np.clip(sound, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(RATE), "-ac", "2",
                    "-i", "-", "-c:a", "libvorbis", "-q:a", "4", str(out)], input=data, check=True)


def make(names: list[str], *, only: str | None = None, plan_only: bool = False) -> dict:
    spec = json.loads(SETS.read_text(encoding="utf-8"))
    model = spec["model"]
    ffmpeg = find_ffmpeg()
    book_path = LIBRARY / "music.json"
    book = json.loads(book_path.read_text(encoding="utf-8")) if book_path.is_file() else {"sets": {}}
    book.update(themes=spec["themes"], default=spec["default"])
    report = {}
    todo = []
    for name in names or list(spec["sets"]):
        if name not in spec["sets"]:
            raise SystemExit(f"no set {name!r} in {SETS.name}; sets: {sorted(spec['sets'])}")
        for cue, entry in spec["sets"][name].items():
            if only and cue != only:
                continue
            target = LIBRARY / name / f"{cue}.ogg"
            listed = book["sets"].get(name, {}).get(cue, {})
            current = target.is_file() and listed.get("prompt") == entry["prompt"] and listed.get("seed") == entry.get("seed")
            if plan_only:
                cost = 0 if current else float(fal_audio.price(model, int(entry["seconds"])))
                print(f"  {'have' if current else 'make'}  {name}/{cue:10s} {entry['seconds']:3d} s  ${cost:.2f}")
                report[f"{name}/{cue}"] = cost
            elif current:
                report[f"{name}/{cue}"] = "have"
            else:
                todo.append((name, cue, entry, target))

    def record(job: tuple) -> tuple:
        """One cue: asked for, looked over (a bad take is asked for once more), levelled and stored."""
        name, cue, entry, target = job
        found: list[str] = []
        try:
            for attempt in range(2):
                seed = int(entry.get("seed", 0)) + attempt * 1000
                raw = fal_audio.text_to_audio(model, entry["prompt"], seconds=int(entry["seconds"]),
                                              out=CACHE / name / f"{cue}.{attempt}.wav", seed=seed,
                                              tag=f"music-{name}-{cue}")
                sound = trimmed(decode(raw, ffmpeg))
                found = problems(sound, int(entry["seconds"]))
                if not found:
                    break
                print(f"{name}/{cue} take {attempt + 1}: {'; '.join(found)}", flush=True)
        except Exception as exc:        # one cue that cannot be had must not lose the others
            return name, cue, None, [f"{type(exc).__name__}: {str(exc)[:300]}"]
        if found:
            return name, cue, None, found
        sound = levelled(sound)
        encode(sound, target, ffmpeg)
        return name, cue, {"file": f"{name}/{cue}.ogg", "seconds": round(len(sound) / RATE, 2),
                           "onsets_per_s": onsets_per_second(sound), "model": model, "prompt": entry["prompt"],
                           "seed": entry.get("seed")}, []

    # The recordings are large and come slowly: a few are fetched side by side.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, cue, listed, found in pool.map(record, todo):
            if listed is None:
                report[f"{name}/{cue}"] = found
                print(f"{name}/{cue}: not made: {'; '.join(found)}", flush=True)
                continue
            book["sets"].setdefault(name, {})[cue] = listed
            book_path.parent.mkdir(parents=True, exist_ok=True)
            book_path.write_text(json.dumps(book, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            report[f"{name}/{cue}"] = listed["seconds"]
            print(f"{name}/{cue}: {listed['seconds']} s, {listed['onsets_per_s']} attacks/s", flush=True)
    if not plan_only:
        spent = sum(float(item.get("estimated_cost_usd") or 0) for item in fal_client.read_ledger().get("entries", []))
        report["ledger_usd"] = round(spent, 2)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sets", nargs="*", help="which sets to make (default: all)")
    parser.add_argument("--only", help="make this cue only")
    parser.add_argument("--plan", action="store_true", help="list the cues and the price, spend nothing")
    parser.add_argument("--budget", help="most the fal ledger may reach in total, in USD")
    args = parser.parse_args()
    if args.budget:
        os.environ["PIXEL_FAL_BUDGET_USD"] = args.budget
    print(json.dumps(make(args.sets, only=args.only, plan_only=args.plan), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
