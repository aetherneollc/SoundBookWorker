#!/usr/bin/env python3
"""The sounds a director puts on the frames that matter: a low boom under a hit or a blast, the
whoosh before a blade lands, a ricochet, brass on the ground, a body going down, a car door, a
blade leaving its scabbard, a safety catch, and a dark swell under a close-up.

    python asset_pipeline/gen_impact_sfx.py

Everything is synthesized here with numpy (48 kHz mono, 16 bit) and written to library/sfx/.
The sounds are layered over the existing gunshots, clashes and explosions, not instead of them.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SFX_DIR = ROOT / "library" / "sfx"
SR = 48_000


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(SR * seconds), dtype=np.float64) / SR


def _lowpass(x: np.ndarray, cutoff_hz: float) -> np.ndarray:
    """One-pole low-pass, run forward."""
    alpha = 1.0 - np.exp(-2.0 * np.pi * cutoff_hz / SR)
    out = np.empty_like(x)
    level = 0.0
    for index, value in enumerate(x):
        level += alpha * (value - level)
        out[index] = level
    return out


def _highpass(x: np.ndarray, cutoff_hz: float) -> np.ndarray:
    return x - _lowpass(x, cutoff_hz)


def _sweep(seconds: float, f0: float, f1: float) -> np.ndarray:
    """A sine gliding from f0 to f1 (exponentially), phase-continuous."""
    t = _t(seconds)
    freq = f0 * (f1 / f0) ** (t / max(seconds, 1e-6))
    return np.sin(2.0 * np.pi * np.cumsum(freq) / SR)


def _write(name: str, samples: np.ndarray, peak: float = 0.9) -> Path:
    samples = samples / max(1e-9, float(np.abs(samples).max())) * peak
    fade = min(len(samples) // 4, int(SR * 0.004))
    samples[-fade:] *= np.linspace(1.0, 0.0, fade)
    path = SFX_DIR / name
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes((samples * 32767.0).astype("<i2").tobytes())
    return path


def impact_boom(rng) -> np.ndarray:
    """A sub-bass drop with a short crack on top: the weight under a hit, a kill or a blast."""
    seconds = 1.1
    t = _t(seconds)
    body = _sweep(seconds, 96.0, 34.0) * np.exp(-t * 4.2)
    second = 0.5 * _sweep(seconds, 150.0, 52.0) * np.exp(-t * 7.5)
    crack = _highpass(rng.standard_normal(len(t)), 900.0) * np.exp(-t * 70.0) * 0.6
    rumble = _lowpass(rng.standard_normal(len(t)), 120.0) * np.exp(-t * 3.0) * 1.6
    return np.tanh(1.6 * (body + second + crack + rumble))


def whoosh(rng) -> np.ndarray:
    """Air being cut: noise that swells, brightens and is gone."""
    seconds = 0.36
    t = _t(seconds)
    shape = np.sin(np.pi * (t / seconds) ** 0.8) ** 2
    noise = rng.standard_normal(len(t))
    dull, bright = _lowpass(noise, 700.0), _highpass(_lowpass(noise, 5200.0), 1400.0)
    mix = t / seconds
    return (dull * (1.0 - mix) + bright * mix * 1.4) * shape


def ricochet(rng) -> np.ndarray:
    """A bullet glancing off metal: a tick, then a whine falling away."""
    seconds = 0.5
    t = _t(seconds)
    tick = _highpass(rng.standard_normal(len(t)), 2500.0) * np.exp(-t * 160.0)
    whine = _sweep(seconds, 3400.0, 1100.0) * np.exp(-t * 9.0) * (1.0 + 0.3 * np.sin(2.0 * np.pi * 31.0 * t))
    ring = 0.3 * np.sin(2.0 * np.pi * 5200.0 * t) * np.exp(-t * 26.0)
    return tick * 0.9 + whine * 0.55 + ring


def shell_casing(rng) -> np.ndarray:
    """Spent brass bouncing on the road: three small pings, each quieter."""
    seconds = 0.6
    out = np.zeros(int(SR * seconds))
    for at, gain, pitch in ((0.03, 1.0, 4300.0), (0.2, 0.55, 4700.0), (0.31, 0.3, 5100.0)):
        t = _t(seconds - at)
        ping = (np.sin(2.0 * np.pi * pitch * t) + 0.5 * np.sin(2.0 * np.pi * pitch * 1.52 * t)) * np.exp(-t * 34.0)
        tick = _highpass(rng.standard_normal(len(t)), 3000.0) * np.exp(-t * 300.0)
        start = int(SR * at)
        out[start:start + len(t)] += gain * (ping + 0.5 * tick)
    return out


def body_fall(rng) -> np.ndarray:
    """A body and its gear hitting the ground."""
    seconds = 0.6
    t = _t(seconds)
    thud = _sweep(seconds, 88.0, 46.0) * np.exp(-t * 11.0)
    cloth = _lowpass(rng.standard_normal(len(t)), 900.0) * np.exp(-t * 16.0) * 1.2
    late = np.zeros(len(t))
    start = int(SR * 0.12)
    tail = t[:len(t) - start]
    late[start:] = (_lowpass(rng.standard_normal(len(tail)), 2400.0) * np.exp(-tail * 30.0)) * 0.5
    return np.tanh(1.4 * (thud + cloth + late))


def door_thunk(rng) -> np.ndarray:
    """A heavy car door closing: latch click, then the slab meeting the frame."""
    seconds = 0.4
    t = _t(seconds)
    click = _highpass(rng.standard_normal(len(t)), 1800.0) * np.exp(-t * 220.0) * 0.5
    slab = (np.sin(2.0 * np.pi * 150.0 * t) + 0.6 * np.sin(2.0 * np.pi * 96.0 * t)) * np.exp(-t * 24.0)
    rattle = _lowpass(rng.standard_normal(len(t)), 1500.0) * np.exp(-t * 42.0) * 0.6
    out = slab + rattle
    shift = int(SR * 0.03)
    out[shift:] = out[:-shift].copy()
    out[:shift] = 0.0
    return click + out


def blade_draw(rng) -> np.ndarray:
    """Steel leaving a scabbard: a scrape that rises into a ring."""
    seconds = 0.6
    t = _t(seconds)
    scrape = _highpass(_lowpass(rng.standard_normal(len(t)), 7000.0), 2200.0) * np.clip(t / 0.3, 0.0, 1.0) \
        * np.exp(-np.clip(t - 0.3, 0.0, None) * 22.0)
    ring = (_sweep(seconds, 2600.0, 4100.0) + 0.5 * _sweep(seconds, 3900.0, 6200.0)) \
        * np.clip((t - 0.18) / 0.1, 0.0, 1.0) * np.exp(-np.clip(t - 0.28, 0.0, None) * 8.0)
    return scrape * 0.7 + ring * 0.5


def rifle_click(rng) -> np.ndarray:
    """A safety catch and a bolt: two dry metallic clicks."""
    seconds = 0.34
    out = np.zeros(int(SR * seconds))
    for at, gain, pitch in ((0.02, 0.8, 2100.0), (0.17, 1.0, 1500.0)):
        t = _t(seconds - at)
        click = _highpass(rng.standard_normal(len(t)), 1200.0) * np.exp(-t * 130.0)
        tone = np.sin(2.0 * np.pi * pitch * t) * np.exp(-t * 60.0)
        start = int(SR * at)
        out[start:start + len(t)] += gain * (click + 0.6 * tone)
    return out


def tension_hit(rng) -> np.ndarray:
    """A dark swell with a soft thump at its start: the sound under a close-up."""
    seconds = 2.2
    t = _t(seconds)
    thump = _sweep(seconds, 70.0, 40.0) * np.exp(-t * 6.0)
    drone = (np.sin(2.0 * np.pi * 55.0 * t) + 0.7 * np.sin(2.0 * np.pi * 82.7 * t)
             + 0.4 * np.sin(2.0 * np.pi * 110.6 * t)) * np.clip(t / 0.5, 0.0, 1.0) * np.exp(-t * 1.5)
    air = _highpass(_lowpass(rng.standard_normal(len(t)), 3000.0), 800.0) * np.clip(t / 0.9, 0.0, 1.0) \
        * np.exp(-t * 1.9) * 0.25
    return thump + 0.5 * drone + air


def hit_heavy(rng) -> np.ndarray:
    """The blow that ends it: a dry crack, the thwack of the body taking it, and a drop underneath."""
    seconds = 0.75
    t = _t(seconds)
    noise = rng.standard_normal(len(t))
    crack = _highpass(noise, 2000.0) * np.exp(-t * 380.0)
    thwack = _highpass(_lowpass(noise, 1800.0), 300.0) * np.exp(-t * 34.0) * 1.3
    knock = _sweep(seconds, 230.0, 70.0) * np.exp(-t * 18.0)
    sub = _sweep(seconds, 92.0, 38.0) * np.exp(-t * 6.5) * 1.2
    return np.tanh(2.2 * (crack + thwack + knock + sub))


def blade_flesh(rng) -> np.ndarray:
    """A blade going through cloth and what is under it: a bright slice, then something wet and dull."""
    seconds = 0.5
    t = _t(seconds)
    noise = rng.standard_normal(len(t))
    slice_ = _highpass(noise, 3000.0) * np.clip(t / 0.02, 0.0, 1.0) * np.exp(-t * 45.0)
    ring = (np.sin(2.0 * np.pi * 3200.0 * t) + 0.6 * np.sin(2.0 * np.pi * 4700.0 * t)) * np.exp(-t * 30.0) * 0.25
    wet = np.zeros(len(t))
    start = int(SR * 0.015)
    tail = t[:len(t) - start]
    wet[start:] = _lowpass(rng.standard_normal(len(tail)), 500.0) * np.exp(-tail * 25.0) * 3.0 \
        + _sweep(seconds, 140.0, 60.0)[:len(tail)] * np.exp(-tail * 16.0)
    return np.tanh(1.5 * (slice_ * 0.8 + ring + wet))


def sniper_shot(rng) -> np.ndarray:
    """A heavy rifle fired in the open: the crack of the round, the blast behind it, and the
    report rolling away off whatever stands around."""
    seconds = 1.9
    t = _t(seconds)
    noise = rng.standard_normal(len(t))
    crack = _highpass(noise, 2400.0) * np.exp(-t * 240.0) * 1.4
    blast = _highpass(_lowpass(noise, 1500.0), 120.0) * np.exp(-t * 22.0) * 1.2
    thump = _sweep(seconds, 140.0, 42.0) * np.exp(-t * 9.0) * 1.3
    roll = np.zeros(len(t))
    for delay, gain in ((0.16, 0.42), (0.33, 0.3), (0.55, 0.2), (0.82, 0.13), (1.15, 0.08)):
        start = int(SR * delay)
        tail = t[:len(t) - start]
        roll[start:] += gain * 3.0 * _lowpass(rng.standard_normal(len(tail)), 900.0 - 500.0 * delay) * np.exp(-tail * 7.0)
    return np.tanh(2.0 * (crack + blast + thump) + roll)


SOUNDS = {
    "impact_boom.wav": (impact_boom, 0.92),
    "whoosh.wav": (whoosh, 0.8),
    "ricochet.wav": (ricochet, 0.8),
    "shell_casing.wav": (shell_casing, 0.6),
    "body_fall.wav": (body_fall, 0.88),
    "door_thunk.wav": (door_thunk, 0.85),
    "blade_draw.wav": (blade_draw, 0.75),
    "rifle_click.wav": (rifle_click, 0.75),
    "tension_hit.wav": (tension_hit, 0.85),
    "hit_heavy.wav": (hit_heavy, 0.95),
    "blade_flesh.wav": (blade_flesh, 0.85),
    "sniper_shot.wav": (sniper_shot, 0.97),
}


def generate_all() -> list[Path]:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    written = []
    for index, (name, (make, peak)) in enumerate(SOUNDS.items()):
        written.append(_write(name, make(np.random.default_rng(4100 + index)), peak))
    return written


if __name__ == "__main__":
    for path in generate_all():
        print(path.name, path.stat().st_size)
