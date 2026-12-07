#!/usr/bin/env python3
"""Synthesize CC0-safe 48kHz 16-bit mono BGM loops and vehicle/combat Foley SFX WAVs."""

from __future__ import annotations

import json
import math
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SFX_DIR = ROOT / "library" / "sfx"
SR = 48000


def _write_wav(path: Path, samples: np.ndarray, peak: float = 0.88) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.asarray(samples, dtype=np.float64)
    mx = float(np.max(np.abs(x))) if len(x) else 1.0
    if mx > 1e-6:
        x = x * (peak / mx)
    pcm = np.clip(np.round(x * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def _lowpass(x: np.ndarray, alpha: float) -> np.ndarray:
    """Fast 1-pole IIR low-pass filter."""
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += alpha * (x[i] - acc)
        y[i] = acc
    return y


def _seamless_crossfade(x: np.ndarray, fade_s: float = 0.06) -> np.ndarray:
    n_fade = min(len(x) // 4, int(SR * fade_s))
    if n_fade < 4:
        return x
    out = x.copy()
    w = np.linspace(0.0, 1.0, n_fade)
    head = x[:n_fade] * w + x[-n_fade:] * (1.0 - w)
    out[:n_fade] = head
    out[-n_fade:] = x[-n_fade:] * w + x[:n_fade] * (1.0 - w)
    return out


def _pluck(freq: float, dur_s: float, rng: np.random.Generator, brightness: float = 0.5) -> np.ndarray:
    n = int(SR * dur_s)
    period = max(8, int(round(SR / max(40.0, freq))))
    buf = rng.uniform(-1.0, 1.0, period)
    out = np.zeros(n, dtype=np.float64)
    idx = 0
    damp = 0.994 - (1.0 - brightness) * 0.008
    for i in range(n):
        nxt = (idx + 1) % period
        val = 0.5 * (buf[idx] + buf[nxt]) * damp
        buf[idx] = val
        out[i] = val
        idx = nxt
    env = np.minimum(1.0, np.arange(n) / (0.004 * SR)) * np.exp(-np.linspace(0, 2.2, n))
    return out * env


def gen_bgm_cyber_night() -> np.ndarray:
    dur = 12.0
    n = int(SR * dur)
    t = np.arange(n) / SR
    bpm = 120.0
    beat_len = 60.0 / bpm  # 0.5s
    sixteenth = beat_len / 4.0

    # Synthwave chord progression (Dm - Bb - C - Am, 2s per chord -> 8s? 3s per chord -> 12s)
    chords = [
        (73.42, [293.66, 349.23, 440.00, 587.33]),  # Dm
        (58.27, [233.08, 293.66, 349.23, 466.16]),  # Bb
        (65.41, [261.63, 329.63, 392.00, 523.25]),  # C
        (55.00, [220.00, 261.63, 329.63, 440.00]),  # Am
    ]
    out = np.zeros(n, dtype=np.float64)
    rng = np.random.default_rng(101)

    for step in range(int(dur / sixteenth)):
        s0 = int(step * sixteenth * SR)
        s1 = min(n, int((step + 1) * sixteenth * SR))
        if s1 <= s0:
            continue
        chord_idx = (step // 12) % 4  # 3s (24 sixteenths? 12 -> 1.5s, 24 -> 3s; 12s / 4 = 24 sixteenths each!)
        chord_idx = min(3, (step * 4) // int(dur / sixteenth))
        root_f, arp_notes = chords[chord_idx]
        tl = np.arange(s1 - s0) / SR

        # Driving 16th saw bass
        phase = (tl * root_f) % 1.0
        saw = (2.0 * phase - 1.0) * 0.55 + np.sin(2 * np.pi * root_f * tl) * 0.45
        env_b = np.exp(-tl * 11.0) * np.minimum(1.0, tl / 0.004)
        out[s0:s1] += saw * env_b * 0.55

        # Shimmering neon arpeggio on 8ths
        if step % 2 == 0:
            af = arp_notes[(step // 2) % len(arp_notes)]
            arp = (np.sin(2 * np.pi * af * tl) + 0.35 * np.sin(4 * np.pi * af * tl)) * np.exp(-tl * 7.5)
            out[s0:s1] += arp * 0.24

        # Four-on-the-floor kick + crisp snare on beats 2 & 4
        if step % 4 == 0:
            kl = np.arange(min(n - s0, int(0.18 * SR))) / SR
            kf = 48.0 + 115.0 * np.exp(-kl * 36.0)
            kick = np.sin(2 * np.pi * np.cumsum(kf) / SR) * np.exp(-kl * 14.0)
            out[s0 : s0 + len(kl)] += kick * 0.72
        elif step % 8 == 4:
            sl = np.arange(min(n - s0, int(0.14 * SR))) / SR
            snare = rng.normal(0, 1, len(sl)) * np.exp(-sl * 18.0) + np.sin(2 * np.pi * 190.0 * sl) * np.exp(-sl * 28.0) * 0.4
            out[s0 : s0 + len(sl)] += snare * 0.38

    return _seamless_crossfade(_lowpass(out, 0.45))


def gen_bgm_ming_siege() -> np.ndarray:
    dur = 12.0
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(202)
    out = np.zeros(n, dtype=np.float64)

    # Low war-horn / cello drone in D-A fifth
    drone = (0.45 * np.sin(2 * np.pi * 73.42 * t) + 0.30 * np.sin(2 * np.pi * 110.0 * t)) * (0.75 + 0.25 * np.sin(2 * np.pi * t / 6.0))
    out += _lowpass(drone, 0.08) * 0.32

    # Pentatonic guzheng motif (D4, E4, F4/G4, A4, C5, D5)
    scale = [293.66, 329.63, 392.00, 440.00, 523.25, 587.33]
    pattern = [0, 3, 2, 1, 3, 4, 5, 3, 2, 0, 1, 3, 4, 2, 1, 0]
    step_s = dur / len(pattern)
    for i, note_i in enumerate(pattern):
        s0 = int(i * step_s * SR)
        pl = _pluck(scale[note_i], 1.15, rng, brightness=0.65)
        k = min(len(pl), n - s0)
        out[s0 : s0 + k] += pl[:k] * 0.48

    # Deep war taiko drum hits every 1.5s + double strike
    for bt in (0.0, 1.5, 3.0, 4.125, 4.5, 6.0, 7.5, 9.0, 10.125, 10.5):
        s0 = int(bt * SR)
        dl = np.arange(min(n - s0, int(0.45 * SR))) / SR
        df = 52.0 + 78.0 * np.exp(-dl * 22.0)
        taiko = np.sin(2 * np.pi * np.cumsum(df) / SR) * np.exp(-dl * 7.5)
        crack = rng.normal(0, 0.25, len(dl)) * np.exp(-dl * 45.0)
        out[s0 : s0 + len(dl)] += (taiko + crack) * 0.78

    return _seamless_crossfade(out)


def gen_bgm_wasteland_pulse() -> np.ndarray:
    dur = 12.0
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(303)
    out = np.zeros(n, dtype=np.float64)

    # Wasteland dusty sub wind pad
    wind = _lowpass(rng.normal(0, 1, n), 0.025) * (0.6 + 0.4 * np.sin(2 * np.pi * t / 4.0))
    out += wind * 0.35

    # Gritty industrial pulse bass (E1 / G1 / A1 / F1)
    step_s = 0.30
    roots = [41.20, 41.20, 49.00, 41.20, 55.00, 41.20, 43.65, 41.20]
    for step in range(int(dur / step_s)):
        s0 = int(step * step_s * SR)
        s1 = min(n, int((step + 1) * step_s * SR))
        tl = np.arange(s1 - s0) / SR
        rf = roots[(step // 4) % len(roots)]
        grit = np.tanh(2.2 * np.sin(2 * np.pi * rf * tl) + 0.9 * np.sin(2 * np.pi * rf * 2.0 * tl))
        out[s0:s1] += grit * np.exp(-tl * 8.0) * np.minimum(1.0, tl / 0.005) * 0.48
        if step % 2 == 0:
            kl = np.arange(min(n - s0, int(0.16 * SR))) / SR
            out[s0 : s0 + len(kl)] += np.sin(2 * np.pi * np.cumsum(46.0 + 90.0 * np.exp(-kl * 32.0)) / SR) * np.exp(-kl * 12.0) * 0.65
        if step % 4 == 2:
            # Metallic anvil clank
            ml = np.arange(min(n - s0, int(0.28 * SR))) / SR
            metal = (np.sin(2 * np.pi * 620.0 * ml) + 0.7 * np.sin(2 * np.pi * 945.0 * ml)) * np.exp(-ml * 16.0)
            out[s0 : s0 + len(ml)] += metal * 0.22

    return _seamless_crossfade(out)


def _engine_harmonic_loop(dur: float, f_lo: float, f_hi: float, flutter: bool = False, vtwin: bool = False, seed: int = 1) -> np.ndarray:
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    # Periodic rev modulation matching seamless loop
    rev = f_lo + (f_hi - f_lo) * (0.5 - 0.5 * np.cos(2 * np.pi * t / dur))
    if vtwin:
        # Irregular 45-deg V-twin firing pulse cadence
        rev = rev * (1.0 + 0.14 * np.sin(2 * np.pi * 9.5 * t))
    ph = np.cumsum(rev / SR) * 2.0 * np.pi
    wave_sig = (
        0.55 * np.sin(ph)
        + 0.38 * np.sin(2.0 * ph + 0.3)
        + 0.24 * np.sin(3.0 * ph)
        + 0.14 * np.sin(4.0 * ph)
    )
    gravel = _lowpass(rng.normal(0, 0.35, n), 0.18 if vtwin else 0.32)
    sig = np.tanh(1.5 * (wave_sig + gravel * 0.55))
    if flutter:
        # Subtle turbo blow-off flutter on decel phase (last 0.7s of 4s cycle)
        dec = np.exp(-((t - dur * 0.78) ** 2) / 0.04)
        fl = np.sin(2 * np.pi * 1650.0 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 14.0 * t)) * dec
        sig += fl * 0.22
    return _seamless_crossfade(_lowpass(sig, 0.36))


def gen_wiper_loop() -> np.ndarray:
    dur = 2.0
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(404)
    noise = _lowpass(rng.normal(0, 1, n), 0.22) - _lowpass(rng.normal(0, 1, n), 0.04)
    # Two swishes per 2s cycle (left & return)
    env = np.exp(-((t - 0.45) ** 2) / 0.025) + 0.85 * np.exp(-((t - 1.35) ** 2) / 0.025)
    rubber_squeak = np.sin(2 * np.pi * 380.0 * t) * np.exp(-((t - 0.52) ** 2) / 0.008) * 0.12
    return _seamless_crossfade(noise * env * 0.9 + rubber_squeak)


def gen_blinker_tick() -> np.ndarray:
    dur = 0.66
    n = int(SR * dur)
    t = np.arange(n) / SR
    out = np.zeros(n, dtype=np.float64)
    for pos_s, f_hz in ((0.03, 1850.0), (0.34, 1280.0)):
        s0 = int(pos_s * SR)
        tl = np.arange(min(n - s0, int(0.03 * SR))) / SR
        click = np.sin(2 * np.pi * f_hz * tl) * np.exp(-tl * 260.0)
        out[s0 : s0 + len(tl)] += click
    return out


def gen_artillery_boom() -> np.ndarray:
    dur = 2.2
    n = int(SR * dur)
    t = np.arange(n) / SR
    rng = np.random.default_rng(505)
    # Incoming whistle (0..0.48s) -> heavy boom + rumble
    whistle_mask = t < 0.50
    wh_f = 920.0 - 540.0 * (t / 0.50)
    whistle = np.where(whistle_mask, np.sin(2 * np.pi * np.cumsum(wh_f) / SR) * np.minimum(1.0, t / 0.1) * 0.18, 0.0)
    bt = np.maximum(0.0, t - 0.46)
    blast_mask = t >= 0.46
    sub = np.sin(2 * np.pi * np.cumsum(38.0 + 95.0 * np.exp(-bt * 14.0)) / SR) * np.exp(-bt * 2.8)
    debris = _lowpass(rng.normal(0, 1, n), 0.14) * np.exp(-bt * 2.2)
    return whistle + np.where(blast_mask, sub * 0.8 + debris * 0.6, 0.0)


def gen_fire_crackle() -> np.ndarray:
    dur = 4.0
    n = int(SR * dur)
    rng = np.random.default_rng(606)
    rumble = _lowpass(rng.normal(0, 0.35, n), 0.04)
    pops = np.zeros(n, dtype=np.float64)
    for _ in range(42):
        s0 = int(rng.integers(0, n - 400))
        tl = np.arange(360) / SR
        pf = float(rng.uniform(1400.0, 3600.0))
        pops[s0 : s0 + 360] += np.sin(2 * np.pi * pf * tl) * np.exp(-tl * 220.0) * float(rng.uniform(0.3, 0.9))
    return _seamless_crossfade(rumble + pops * 0.75)


def build_all() -> dict[str, str]:
    files = {
        "bgm_cyber_night.wav": (gen_bgm_cyber_night(), 0.72),
        "bgm_ming_siege.wav": (gen_bgm_ming_siege(), 0.74),
        "bgm_wasteland_pulse.wav": (gen_bgm_wasteland_pulse(), 0.74),
        "jdm_turbo_loop.wav": (_engine_harmonic_loop(4.0, 92.0, 148.0, flutter=True, seed=11), 0.80),
        "suv_v8_loop.wav": (_engine_harmonic_loop(4.0, 48.0, 74.0, seed=22), 0.82),
        "moto_sport_loop.wav": (_engine_harmonic_loop(4.0, 155.0, 270.0, seed=33), 0.76),
        "moto_cruiser_loop.wav": (_engine_harmonic_loop(4.0, 56.0, 88.0, vtwin=True, seed=44), 0.82),
        "wiper_loop.wav": (gen_wiper_loop(), 0.70),
        "blinker_tick.wav": (gen_blinker_tick(), 0.85),
        "artillery_boom.wav": (gen_artillery_boom(), 0.90),
        "fire_crackle.wav": (gen_fire_crackle(), 0.75),
    }
    report: dict[str, str] = {}
    for fname, (sig, pk) in files.items():
        p = SFX_DIR / fname
        _write_wav(p, sig, peak=pk)
        report[fname] = f"{p.stat().st_size} bytes"
    return report


if __name__ == "__main__":
    print(json.dumps(build_all(), ensure_ascii=False, indent=2))
