#!/usr/bin/env python3
"""Procedural retro-arcade 48kHz PCM WAV SFX generator for godot_pixel."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SFX_DIR = ROOT / "library" / "sfx"
SR = 48_000


def _write_wav(path: Path, mono: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(mono))) if mono.size else 1.0
    if peak > 0.95:
        mono = mono * (0.92 / peak)
    pcm = np.clip(np.round(mono * 32767.0), -32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setparams((1, 2, SR, len(pcm), "NONE", ""))
        wf.writeframes(pcm.tobytes())
    return path


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(round(seconds * SR)), dtype=np.float64) / SR


def _gunshot_single(rng: np.random.Generator, duration: float = 0.28) -> np.ndarray:
    t = _t(duration)
    noise = rng.uniform(-1.0, 1.0, size=t.shape)
    # Sharp transient crack + low punch sweep + gritty tail
    crack = np.exp(-t * 95.0) * noise * 0.9
    sweep = np.sin(np.cumsum(2.0 * np.pi * (240.0 * np.exp(-t * 28.0) + 55.0) / SR)) * np.exp(-t * 22.0) * 0.75
    tail = np.exp(-t * 14.0) * np.convolve(noise, np.ones(12) / 12.0, mode="same") * 0.35
    return crack + sweep + tail


def generate_all(out_dir: Path = SFX_DIR) -> list[Path]:
    rng = np.random.default_rng(1644)
    written: list[Path] = []

    # 1. gunshot_heavy.wav
    written.append(_write_wav(out_dir / "gunshot_heavy.wav", _gunshot_single(rng, 0.34)))

    # 2. rifle_burst.wav (3 rapid shots)
    burst = np.zeros(int(0.65 * SR), dtype=np.float64)
    shot = _gunshot_single(rng, 0.22)
    for idx, offset_s in enumerate((0.0, 0.11, 0.22)):
        start = int(offset_s * SR)
        end = min(len(burst), start + len(shot))
        burst[start:end] += shot[: end - start] * (0.92 if idx == 1 else 1.0)
    written.append(_write_wav(out_dir / "rifle_burst.wav", burst))

    # 3. sword_slash.wav (fast air whoosh + metallic zip)
    t = _t(0.24)
    noise = rng.uniform(-1.0, 1.0, size=t.shape)
    whoosh = np.sin(np.pi * np.clip(t / 0.16, 0.0, 1.0)) * np.exp(-t * 8.0) * np.convolve(noise, np.ones(8) / 8.0, mode="same") * 0.6
    zip_tone = np.sin(2.0 * np.pi * (950.0 - 650.0 * (t / 0.24)) * t) * np.exp(-t * 18.0) * 0.35
    written.append(_write_wav(out_dir / "sword_slash.wav", whoosh + zip_tone))

    # 4. blade_clash.wav (bright metallic clang + shimmer)
    t = _t(0.45)
    ring = (
        np.sin(2.0 * np.pi * 1420.0 * t) * 0.40
        + np.sin(2.0 * np.pi * 2380.0 * t) * 0.30
        + np.sin(2.0 * np.pi * 3650.0 * t) * 0.20
    ) * np.exp(-t * 9.5)
    spark = rng.uniform(-1.0, 1.0, size=t.shape) * np.exp(-t * 60.0) * 0.55
    written.append(_write_wav(out_dir / "blade_clash.wav", ring + spark))

    # 5. hit_impact.wav (punchy arcade thud)
    t = _t(0.20)
    thud = np.sin(np.cumsum(2.0 * np.pi * (160.0 * np.exp(-t * 32.0) + 42.0) / SR)) * np.exp(-t * 24.0) * 0.85
    crunch = rng.uniform(-1.0, 1.0, size=t.shape) * np.exp(-t * 45.0) * 0.50
    written.append(_write_wav(out_dir / "hit_impact.wav", thud + crunch))

    # 6. explosion_big.wav (arcade sub-boom + rumble + crackle)
    t = _t(1.10)
    noise = rng.uniform(-1.0, 1.0, size=t.shape)
    sub = np.sin(np.cumsum(2.0 * np.pi * (115.0 * np.exp(-t * 6.5) + 28.0) / SR)) * np.exp(-t * 3.8) * 0.75
    rumble = np.convolve(noise, np.ones(40) / 40.0, mode="same") * np.exp(-t * 2.7) * 0.85
    crackle = np.where(np.abs(noise) > 0.88, noise, 0.0) * np.exp(-t * 4.5) * 0.45
    written.append(_write_wav(out_dir / "explosion_big.wav", sub + rumble + crackle))

    # 7. engine_roar.wav (2.5s revving sports car / moto loopable roar)
    t = _t(2.50)
    rpm = 62.0 + 38.0 * np.sin(2.0 * np.pi * 0.4 * t) + 16.0 * np.clip((t - 0.6) / 1.4, 0.0, 1.0)
    phase = np.cumsum(2.0 * np.pi * rpm / SR)
    growl = 0.42 * np.sin(phase) + 0.28 * np.sin(2.0 * phase) + 0.18 * np.sin(3.0 * phase) + 0.10 * np.sin(5.0 * phase)
    road = np.convolve(rng.uniform(-1.0, 1.0, size=t.shape), np.ones(20) / 20.0, mode="same") * 0.22
    env = np.minimum(1.0, np.minimum(t / 0.12, (2.50 - t) / 0.18))
    written.append(_write_wav(out_dir / "engine_roar.wav", env * (growl * 0.65 + road)))

    # 8. tire_screech.wav
    t = _t(0.70)
    screech_freq = 1180.0 + 180.0 * np.sin(2.0 * np.pi * 11.0 * t)
    screech = np.sin(np.cumsum(2.0 * np.pi * screech_freq / SR)) * 0.35 + rng.uniform(-1.0, 1.0, size=t.shape) * 0.18
    env = np.sin(np.pi * np.clip(t / 0.70, 0.0, 1.0)) ** 0.7
    written.append(_write_wav(out_dir / "tire_screech.wav", env * screech))

    # 9. rain_loop.wav (3.0s steady night rain)
    t = _t(3.00)
    noise = rng.uniform(-1.0, 1.0, size=t.shape)
    wash = np.convolve(noise, np.ones(10) / 10.0, mode="same") * 0.35
    drops = np.where(rng.random(len(t)) < 0.0025, rng.uniform(-0.8, 0.8, size=t.shape), 0.0)
    drops = np.convolve(drops, np.exp(-np.arange(160) / 28.0), mode="same")
    env = np.minimum(1.0, np.minimum(t / 0.08, (3.00 - t) / 0.08))
    written.append(_write_wav(out_dir / "rain_loop.wav", env * (wash + drops * 0.45)))

    # 10. wind_ambience.wav (3.0s atmospheric wind)
    t = _t(3.00)
    noise = rng.uniform(-1.0, 1.0, size=t.shape)
    low_wind = np.convolve(noise, np.ones(90) / 90.0, mode="same") * (0.45 + 0.25 * np.sin(2.0 * np.pi * 0.33 * t))
    env = np.minimum(1.0, np.minimum(t / 0.15, (3.00 - t) / 0.15))
    written.append(_write_wav(out_dir / "wind_ambience.wav", env * low_wind))

    return written


if __name__ == "__main__":
    files = generate_all()
    print(f"Generated {len(files)} SFX files in {SFX_DIR}")
