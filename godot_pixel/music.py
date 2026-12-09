#!/usr/bin/env python3
"""The score of a film: one music track for its whole length, cut from its world's recorded cues.

A world's cues are recordings in library/music/<set>/ (made once by asset_pipeline/make_music.py):
calm, tension, battle, chase, aftermath. The director says what each shot is (cue_of), this module
decides which cue plays where and writes the track:

  which   a fight plays the battle cue, and it keeps playing through the close-ups and the lines
          between two bouts of it; the road plays the chase cue; what follows a fight plays the
          aftermath; a weapon raised or a close-up plays tension; everything else is calm. A
          stretch of a few seconds does not get a cue of its own, except a fight and the
          tension that builds straight into one.
  how     cues cross-fade into each other (a fight comes in at once), every cue carries on from
          where it last stopped instead of starting over, the music drops under every spoken
          line and comes back after it, and it fades out with the film.

No world set, no ffmpeg or a missing recording: no track is written and the film keeps the theme's
loop. The mix never fails a film.
"""

from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library" / "music"
RATE = 48_000
CUES = ("calm", "tension", "battle", "chase", "aftermath")
STAND_IN = {"chase": ("battle", "tension"), "tension": ("calm",), "aftermath": ("calm",), "battle": ("chase", "tension"),
            "calm": ("aftermath", "tension")}
# Recordings are all at one loudness (-20 dB RMS; a voice line is about -22). Between lines the
# score plays at GAIN; under a line it drops to GAIN x UNDER_SPEECH, some 7 dB below the voice.
GAIN = {"calm": 0.8, "tension": 0.85, "battle": 1.05, "chase": 1.0, "aftermath": 0.8}
UNDER_SPEECH = {"calm": 0.42, "tension": 0.42, "battle": 0.45, "chase": 0.45, "aftermath": 0.42}
FADE_S = {"calm": 1.4, "tension": 1.0, "battle": 0.15, "chase": 0.5, "aftermath": 1.6}     # how a cue comes in
BRIEF_S = 8.0               # a stretch shorter than this joins the cue before it, unless it is a fight
SHORTEST_S = 4.0            # the same for tension that leads straight into a fight: the build-up is kept
BRIDGE_S = 14.0             # two bouts of fighting this close together are scored as one
LOOP_S = 2.0                # the end of a recording is folded into its start over this long, to loop


def cue_of(kind: str, mood: str) -> str:
    """The cue a shot asks for on its own, from what the director staged it as."""
    if kind == "fight":
        return "battle"
    if kind == "drive" or mood == "road":
        return "chase"
    if mood == "aftermath":
        return "aftermath"
    if kind == "closeup" or mood in {"threat", "tense"}:
        return "tension"
    return "calm"


def plan(shots: list[tuple[int, int, str, str]], fps: int = 24) -> list[tuple[int, int, str]]:
    """(first frame, end frame, cue) for each stretch of the film, from its shots as
    (first frame, end frame, cue asked for, place). See the module text for the rules."""
    if not shots:
        return []
    cues = [cue for _, _, cue, _ in shots]
    # A fight goes on through what is cut into it: between two bouts in the same place, a few
    # seconds of close-up or talk do not stop the music.
    last_fight = None
    for index, (start, end, cue, where) in enumerate(shots):
        if cue != "battle":
            continue
        if last_fight is not None and shots[last_fight][3] == where \
                and (start - shots[last_fight][1]) / fps <= BRIDGE_S:
            for between in range(last_fight + 1, index):
                cues[between] = "battle"
        last_fight = index
    # What comes straight after a fight in the same place is its aftermath, not a fresh calm; so
    # is a look at the map that is cut in after it (a shot with no place of its own).
    for index in range(1, len(shots)):
        if cues[index] in {"calm", "tension"} and cues[index - 1] in {"battle", "aftermath"} \
                and (shots[index][3] == shots[index - 1][3] or not shots[index][3]):
            cues[index] = "aftermath"
    stretches: list[list] = []
    for (start, end, _, _), cue in zip(shots, cues):
        if stretches and stretches[-1][2] == cue:
            stretches[-1][1] = end
        else:
            stretches.append([start, end, cue])
    # A few seconds are not worth a change of music.
    merged: list[list] = []
    for number, stretch in enumerate(stretches):
        follows = stretches[number + 1][2] if number + 1 < len(stretches) else None
        least = SHORTEST_S if stretch[2] == "tension" and follows == "battle" else BRIEF_S
        short = (stretch[1] - stretch[0]) / fps < least
        if merged and merged[-1][2] == stretch[2]:
            merged[-1][1] = stretch[1]
        elif merged and short and stretch[2] != "battle":
            merged[-1][1] = stretch[1]
        else:
            merged.append(stretch)
    return [(int(a), int(b), str(c)) for a, b, c in merged]


def book() -> dict:
    path = LIBRARY / "music.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def set_for(theme: str, named: str | None = None) -> dict:
    """cue -> recording for a world: its own set, or the default one. Empty when there is none."""
    listed = book()
    sets = listed.get("sets") or {}
    name = named or (listed.get("themes") or {}).get(theme) or listed.get("default")
    found = sets.get(name) or sets.get(listed.get("default")) or {}
    return {cue: LIBRARY / entry["file"] for cue, entry in found.items() if (LIBRARY / entry["file"]).is_file()}


def _load(path: Path, ffmpeg: str) -> np.ndarray:
    """A recording as float32 stereo at 48 kHz, its end folded into its start so it loops."""
    raw = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "s16le", "-ac", "2",
                          "-ar", str(RATE), "-"], check=True, capture_output=True).stdout
    sound = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0
    fold = min(int(RATE * LOOP_S), len(sound) // 4)
    if fold < 64:
        return sound
    ramp = np.linspace(0.0, 1.0, fold, dtype=np.float32)[:, None]
    body = sound[:len(sound) - fold].copy()
    body[:fold] = body[:fold] * np.sqrt(ramp) + sound[len(sound) - fold:] * np.sqrt(1.0 - ramp)
    return body


def _take(sound: np.ndarray, start: int, count: int) -> np.ndarray:
    """`count` samples of a looping recording from sample `start`."""
    index = (start + np.arange(count)) % len(sound)
    return sound[index]


def write(out: Path, theme: str, shots: list[tuple[int, int, str, str]], speech: list[tuple[int, int]],
          total_frames: int, ffmpeg: str, *, fps: int = 24, level: float = 1.0, named: str | None = None) -> dict | None:
    """Write the film's music to `out` (WAV). `shots` as for plan(); `speech` is (first frame,
    end frame) of every spoken line. Returns {"file", "cues": [...]} or None when the world has
    no music to score with."""
    try:
        files = set_for(theme, named)
        if not files or not ffmpeg:
            return None
        stretches = plan(shots, fps)
        if not stretches:
            return None
        stretches[-1] = (stretches[-1][0], total_frames, stretches[-1][2])

        def recording(cue: str) -> str | None:
            return next((name for name in (cue,) + STAND_IN.get(cue, ()) if name in files), None)

        loaded: dict[str, np.ndarray] = {}
        heads: dict[str, int] = {}
        total = int(total_frames * RATE / fps)
        bed = np.zeros((total, 2), dtype=np.float32)
        duck = np.ones(total, dtype=np.float32)
        used = []
        for number, (first, end, cue) in enumerate(stretches):
            source = recording(cue)
            if source is None:
                continue
            if source not in loaded:
                loaded[source] = _load(files[source], ffmpeg)
            fade_in = int(RATE * (FADE_S[cue] if number else min(0.6, FADE_S[cue])))
            later = stretches[number + 1][2] if number + 1 < len(stretches) else None
            fade_out = int(RATE * (FADE_S[later] if later else 2.5))
            start = max(0, int(first * RATE / fps))
            stop = min(total, int(end * RATE / fps) + (fade_out if later else 0))    # it rings on under the next cue's entry
            if stop <= start:
                continue
            piece = _take(loaded[source], heads.get(source, 0), stop - start) * (GAIN[cue] * level)
            heads[source] = (heads.get(source, 0) + stop - start) % len(loaded[source])
            shape = np.ones(stop - start, dtype=np.float32)
            rise = min(fade_in, len(shape))
            shape[:rise] = np.sqrt(np.linspace(0.0, 1.0, rise, dtype=np.float32))
            fall = min(fade_out, len(shape))
            shape[len(shape) - fall:] *= np.sqrt(np.linspace(1.0, 0.0, fall, dtype=np.float32))
            bed[start:stop] += piece * shape[:, None]
            under = UNDER_SPEECH[cue]
            for said_from, said_to in speech:
                a, b = int(said_from * RATE / fps), int(said_to * RATE / fps)
                if b <= start or a >= stop:
                    continue
                down, up = int(RATE * 0.15), int(RATE * 0.5)
                a0, b1 = max(0, a - down), min(total, b + up)
                dip = np.full(b1 - a0, under, dtype=np.float32)
                dip[:a - a0] = np.linspace(1.0, under, a - a0, dtype=np.float32)
                if b1 > b:
                    dip[len(dip) - (b1 - b):] = np.linspace(under, 1.0, b1 - b, dtype=np.float32)
                duck[a0:b1] = np.minimum(duck[a0:b1], dip)
            used.append({"cue": cue, "from_s": round(first / fps, 1), "to_s": round(end / fps, 1), "recording": source})
        if not used:
            return None
        bed *= duck[:, None]
        np.clip(bed, -1.0, 1.0, out=bed)
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes((bed * 32767.0).astype("<i2").tobytes())
        return {"file": out.name, "cues": used}
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError) as exc:
        print(f"music: no score written ({exc})")
        return None
