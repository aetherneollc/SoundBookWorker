#!/usr/bin/env python3
"""Twelve material-distinct combat and occult foley hits for godot_pixel.

48 kHz, mono, 16-bit PCM, matching library/sfx (sword_slash.wav, blade_clash.wav).
Each hit is modal synthesis plus noise: wood partials, bone clicks, steel rings,
air rips, and spiritual sear. Peak is normalized to about -1.5 dBFS with the DC
removed. No flat sine beeps.

    python godot_pixel/asset_pipeline/build_combat_material_sfx.py
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parent.parent
SFX_DIR = ROOT / "library" / "sfx"
SR = 48_000
TARGET = 10.0 ** (-1.5 / 20.0)  # about -1.5 dBFS

SOUNDS: tuple[tuple[str, float], ...] = (
    ("peachwood_whoosh.wav", 0.32),
    ("claw_slash.wav", 0.30),
    ("wood_claw_clash.wav", 0.38),
    ("wood_steel_clash.wav", 0.42),
    ("claw_steel_clash.wav", 0.40),
    ("talisman_sear_hit.wav", 0.52),
    ("wood_flesh_hit.wav", 0.32),
    ("wood_armor_hit.wav", 0.35),
    ("claw_rend_hit.wav", 0.38),
    ("claw_armor_scrape.wav", 0.36),
    ("blade_armor_hit.wav", 0.38),
    ("talisman_ignite.wav", 0.45),
)


def n_of(seconds: float) -> int:
    return int(round(seconds * SR))


def timebase(n: int) -> np.ndarray:
    return np.arange(n, dtype=np.float64) / SR


def add(dst: np.ndarray, src: np.ndarray, at: float = 0.0) -> None:
    start = int(round(at * SR))
    if start >= len(dst) or start < 0:
        return
    count = min(len(src), len(dst) - start)
    if count > 0:
        dst[start:start + count] += src[:count]


def lowpass(x: np.ndarray, cutoff: float, order: int = 4) -> np.ndarray:
    sos = signal.butter(order, min(cutoff, SR * 0.45), btype="lowpass", fs=SR, output="sos")
    return signal.sosfilt(sos, x)


def highpass(x: np.ndarray, cutoff: float, order: int = 2) -> np.ndarray:
    sos = signal.butter(order, max(10.0, cutoff), btype="highpass", fs=SR, output="sos")
    return signal.sosfilt(sos, x)


def bandpass(x: np.ndarray, lo: float, hi: float, order: int = 3) -> np.ndarray:
    lo = max(25.0, float(lo))
    hi = min(SR * 0.45, float(hi))
    if hi <= lo * 1.08:
        hi = lo * 1.25
    sos = signal.butter(order, [lo, hi], btype="bandpass", fs=SR, output="sos")
    return signal.sosfilt(sos, x)


def sweep_resonator(x: np.ndarray, freq: np.ndarray, q: float) -> np.ndarray:
    """Causal RBJ bandpass whose center frequency moves per sample."""
    out = np.empty_like(x)
    x1 = x2 = y1 = y2 = 0.0
    q = max(0.4, float(q))
    for index, sample in enumerate(x):
        f = float(np.clip(freq[index], 45.0, SR * 0.42))
        w0 = 2.0 * math.pi * f / SR
        alpha = math.sin(w0) / (2.0 * q)
        a0 = 1.0 + alpha
        b0 = alpha / a0
        b2 = -alpha / a0
        a1 = (-2.0 * math.cos(w0)) / a0
        a2 = (1.0 - alpha) / a0
        y = b0 * sample + b2 * x2 - a1 * y1 - a2 * y2
        x2 = x1
        x1 = float(sample)
        y2 = y1
        y1 = y
        out[index] = y
    return out


def exp_env(n: int, decay: float) -> np.ndarray:
    return np.exp(-timebase(n) * decay)


def modal(n: int, partials: list[tuple[float, float, float]], rng: np.random.Generator) -> np.ndarray:
    """Inharmonic decaying partials: (hz, amplitude, decay rate)."""
    t = timebase(n)
    out = np.zeros(n, dtype=np.float64)
    for freq, amp, decay in partials:
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        out += amp * np.sin(2.0 * math.pi * freq * t + phase) * np.exp(-t * decay)
    return out


def noise(n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.standard_normal(n)


def crackle(n: int, rng: np.random.Generator, rate: float, decay: float, lo: float, hi: float) -> np.ndarray:
    """Sparse filtered impulses: paper, embers, talisman sparks."""
    impulses = np.zeros(n, dtype=np.float64)
    count = max(1, int(rate * n / SR))
    starts = rng.integers(0, n, size=count)
    signs = rng.choice(np.array([-1.0, 1.0]), size=count)
    gains = rng.uniform(0.35, 1.0, size=count)
    impulses[starts] += signs * gains
    burst = bandpass(impulses, lo, hi, order=2)
    return burst * exp_env(n, decay)


def pitch_sweep(n: int, f0: float, f1: float) -> np.ndarray:
    t = timebase(n)
    frac = t / max(t[-1], 1e-6)
    freq = f0 * (f1 / f0) ** frac
    phase = np.cumsum(freq) / SR
    return np.sin(2.0 * np.pi * phase)


def log_sweep_hz(n: int, f0: float, f1: float) -> np.ndarray:
    t = timebase(n)
    frac = t / max(t[-1], 1e-6)
    return f0 * (f1 / f0) ** frac


def finalize(x: np.ndarray) -> np.ndarray:
    x = highpass(np.asarray(x, dtype=np.float64), 26.0)
    x -= np.mean(x)
    fade = min(len(x) // 8, int(0.005 * SR))
    if fade > 1:
        x[-fade:] *= np.linspace(1.0, 0.0, fade)
    x -= np.mean(x)
    peak = float(np.max(np.abs(x)))
    if peak < 1e-8:
        raise RuntimeError("refusing to write a silent buffer")
    x *= TARGET / peak
    pcm = np.rint(x * 32767.0).astype(np.int32)
    if int(np.max(np.abs(pcm))) >= 32767:
        raise RuntimeError("quantized peak clipped")
    return np.clip(pcm, -32767, 32767).astype("<i2")


def write_wav(name: str, pcm: np.ndarray) -> Path:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    path = SFX_DIR / name
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SR)
        handle.writeframes(pcm.tobytes())
    return path


def peachwood_whoosh(rng: np.random.Generator, n: int) -> np.ndarray:
    """Dry hardwood air-cut plus a thin bronze / cinnabar chime."""
    t = timebase(n)
    shape = np.sin(np.pi * np.clip(t / 0.28, 0.0, 1.0)) ** 1.2
    air = bandpass(noise(n, rng), 1100.0, 3200.0)
    freq = log_sweep_hz(n, 1400.0, 3000.0)
    whoosh = sweep_resonator(air, freq, q=2.2) * shape
    wood = modal(n, [(520.0, 0.28, 48.0), (780.0, 0.16, 55.0)], rng)
    chime = modal(n, [(2680.0, 0.12, 12.0), (4100.0, 0.06, 16.0)], rng)
    chime *= np.clip((t - 0.05) / 0.02, 0.0, 1.0)
    return whoosh * 1.25 + wood * 0.22 + chime * 0.18


def claw_slash(rng: np.random.Generator, n: int) -> np.ndarray:
    """Three razor air-rips, micro-transients 18 ms apart."""
    out = np.zeros(n, dtype=np.float64)
    for index, start in enumerate((0.0, 0.018, 0.036)):
        length = n_of(0.07)
        t = timebase(length)
        click = highpass(noise(length, rng), 7000.0) * np.exp(-t * 260.0)
        f0 = (11200.0, 9600.0, 12400.0)[index]
        f1 = (5400.0, 4800.0, 6200.0)[index]
        rip = pitch_sweep(length, f0, f1) * np.exp(-t * 46.0)
        air_freq = log_sweep_hz(length, 9800.0 - index * 300.0, 4600.0)
        air = sweep_resonator(noise(length, rng), air_freq, q=6.5) * np.exp(-t * 24.0)
        add(out, click * 1.35 + rip * 0.12 + air * 0.7, start)
    return out


def wood_claw_clash(rng: np.random.Generator, n: int) -> np.ndarray:
    """Mahogany modes 280–920 Hz, a bone click, and a short talisman spark."""
    t = timebase(n)
    knock = modal(
        n,
        [
            (280.0, 1.00, 16.0),
            (410.0, 0.72, 18.0),
            (630.0, 0.58, 22.0),
            (790.0, 0.36, 26.0),
            (920.0, 0.28, 30.0),
        ],
        rng,
    )
    thump = pitch_sweep(n, 180.0, 90.0) * np.exp(-t * 28.0) * 0.35
    click_n = n_of(0.05)
    click = highpass(noise(click_n, rng), 3200.0) * exp_env(click_n, 220.0)
    tick = modal(click_n, [(2140.0, 0.7, 90.0), (3380.0, 0.35, 120.0)], rng)
    spark = crackle(n_of(0.12), rng, rate=220.0, decay=14.0, lo=5500.0, hi=12000.0)
    out = knock * 0.7 + thump * 0.25
    add(out, click * 2.4 + tick * 1.6, 0.001)
    add(out, spark * 2.0, 0.006)
    return out


def wood_steel_clash(rng: np.random.Generator, n: int) -> np.ndarray:
    """Hardwood thwack parrying a blade: dull wood body, long steel partials."""
    t = timebase(n)
    wood = modal(
        n,
        [(150.0, 1.0, 18.0), (230.0, 0.75, 16.0), (340.0, 0.4, 22.0)],
        rng,
    )
    impact = lowpass(noise(n, rng), 480.0) * np.exp(-t * 42.0)
    ring = modal(
        n,
        [(3600.0, 0.42, 8.0), (5400.0, 0.24, 10.0), (7600.0, 0.1, 14.0)],
        rng,
    )
    ring *= np.clip(t / 0.006, 0.0, 1.0)
    return wood * 1.25 + impact * 0.5 + ring * 0.7


def claw_steel_clash(rng: np.random.Generator, n: int) -> np.ndarray:
    """Talons screeching off steel: rising scrape, then a high ring."""
    t = timebase(n)
    freq = np.empty(n, dtype=np.float64)
    split = int(0.16 * SR)
    freq[:split] = log_sweep_hz(split, 2200.0, 4800.0)
    freq[split:] = log_sweep_hz(n - split, 4800.0, 2600.0)
    scrape = sweep_resonator(noise(n, rng), freq, q=8.0)
    scrape = bandpass(scrape, 1800.0, 6200.0)
    scrape *= np.exp(-np.clip(t - 0.04, 0.0, None) * 5.0) * np.clip(t / 0.01, 0.0, 1.0)
    ring = modal(
        n,
        [(2900.0, 0.5, 7.5), (4300.0, 0.32, 9.0), (5600.0, 0.16, 12.0)],
        rng,
    )
    ring *= np.clip((t - 0.03) / 0.015, 0.0, 1.0)
    return scrape * 1.1 + ring * 0.65


def talisman_sear_hit(rng: np.random.Generator, n: int) -> np.ndarray:
    """Spiritual thunder, exorcism sizzle, and a low sub thump."""
    t = timebase(n)
    thunder = noise(n, rng) * np.exp(-t * 55.0)
    boom = pitch_sweep(n, 92.0, 40.0) * np.exp(-t * 8.0)
    sub = np.sin(2.0 * np.pi * 48.0 * t) * np.exp(-t * 4.6)
    sear = highpass(noise(n, rng), 4800.0) * np.exp(-t * 4.0)
    sear *= 0.55 + 0.45 * (rng.random(n) < 0.06)
    spirit = pitch_sweep(n, 1800.0, 4200.0) * np.exp(-t * 8.0) * np.clip(t / 0.012, 0.0, 1.0)
    ping = modal(n, [(2400.0, 0.28, 11.0), (4600.0, 0.14, 14.0)], rng)
    return thunder * 0.55 + boom * 0.5 + sub * 0.38 + sear * 1.15 + spirit * 0.35 + ping * 0.4


def wood_flesh_hit(rng: np.random.Generator, n: int) -> np.ndarray:
    """Crisp hardwood slap and a body thud. No metal partials."""
    t = timebase(n)
    slap = lowpass(noise(n, rng), 2200.0) * np.exp(-t * 70.0)
    cloth = bandpass(noise(n, rng), 350.0, 1100.0) * np.exp(-t * 16.0)
    wood = modal(n, [(210.0, 0.7, 36.0), (390.0, 0.45, 42.0), (560.0, 0.2, 55.0)], rng)
    thud = pitch_sweep(n, 96.0, 58.0) * np.exp(-t * 12.0)
    return lowpass(slap * 1.7 + cloth * 1.15 + wood * 1.25 + thud * 0.16, 2200.0)


def wood_armor_hit(rng: np.random.Generator, n: int) -> np.ndarray:
    """Hollow wood knock plus a short armor clank."""
    t = timebase(n)
    hollow = modal(
        n,
        [(320.0, 0.45, 22.0), (610.0, 0.85, 18.0), (930.0, 0.4, 26.0)],
        rng,
    )
    knock = lowpass(noise(n, rng), 900.0) * np.exp(-t * 40.0)
    clank = modal(
        n,
        [(2100.0, 0.45, 18.0), (2800.0, 0.22, 22.0)],
        rng,
    )
    return hollow * 1.35 + knock * 0.4 + clank * 0.72


def claw_rend_hit(rng: np.random.Generator, n: int) -> np.ndarray:
    """Cloth tear plus a wet visceral slash. No steel ring."""
    t = timebase(n)
    tear = highpass(noise(n, rng), 1800.0) * np.exp(-t * 11.0)
    stutter = 0.45 + 0.55 * (np.sin(2.0 * np.pi * 47.0 * t) > 0.2)
    tear *= stutter
    wet = lowpass(noise(n, rng), 520.0) * np.exp(-t * 8.0)
    squelch = np.zeros(n, dtype=np.float64)
    for at, gain in ((0.02, 1.0), (0.07, 0.65)):
        length = n_of(0.06)
        blob = lowpass(noise(length, rng), 380.0) * exp_env(length, 28.0)
        add(squelch, blob * gain, at)
    glide = pitch_sweep(n, 340.0, 130.0) * np.exp(-t * 10.0)
    return tear * 0.75 + wet * 0.4 + squelch * 0.85 + glide * 0.3


def claw_armor_scrape(rng: np.random.Generator, n: int) -> np.ndarray:
    """Claws raking armor: a clank, then a dipping metallic screech."""
    t = timebase(n)
    clank = modal(n, [(1040.0, 0.8, 22.0), (1560.0, 0.35, 26.0)], rng) * np.exp(-t * 6.0)
    freq = np.empty(n, dtype=np.float64)
    a = int(0.10 * SR)
    b = int(0.20 * SR)
    freq[:a] = log_sweep_hz(a, 2800.0, 900.0)
    freq[a:b] = log_sweep_hz(b - a, 900.0, 2400.0)
    freq[b:] = log_sweep_hz(n - b, 2400.0, 700.0)
    screech = sweep_resonator(noise(n, rng), freq, q=7.0)
    screech *= np.clip(t / 0.01, 0.0, 1.0) * np.exp(-np.clip(t - 0.06, 0.0, None) * 6.5)
    grit = bandpass(noise(n, rng), 500.0, 2200.0) * np.exp(-t * 20.0)
    return clank * 1.15 + screech * 0.55 + grit * 0.85


def blade_armor_hit(rng: np.random.Generator, n: int) -> np.ndarray:
    """Steel biting armor: heavy crunch plus a high armor ring."""
    t = timebase(n)
    crunch = bandpass(noise(n, rng), 140.0, 1600.0) * np.exp(-t * 32.0)
    crunch = np.tanh(2.2 * crunch)
    body = modal(
        n,
        [(165.0, 0.8, 14.0), (248.0, 0.65, 12.0), (390.0, 0.4, 16.0), (510.0, 0.25, 18.0)],
        rng,
    )
    ring = modal(
        n,
        [(7200.0, 0.55, 8.0), (9800.0, 0.32, 11.0), (12400.0, 0.14, 15.0)],
        rng,
    )
    return crunch * 1.05 + body * 0.75 + ring * 0.62


def talisman_ignite(rng: np.random.Generator, n: int) -> np.ndarray:
    """Paper snap, a sudden spiritual-flame whoosh, then ember crackle."""
    t = timebase(n)
    snap_n = n_of(0.03)
    snap = highpass(noise(snap_n, rng), 3500.0) * exp_env(snap_n, 420.0)
    paper = modal(snap_n, [(1680.0, 0.6, 80.0), (2460.0, 0.25, 95.0)], rng)
    whoosh_env = np.clip(t / 0.045, 0.0, 1.0) * np.exp(-np.clip(t - 0.07, 0.0, None) * 6.0)
    freq = log_sweep_hz(n, 280.0, 820.0)
    whoosh = sweep_resonator(noise(n, rng), freq, q=1.5) * whoosh_env
    flame = bandpass(noise(n, rng), 350.0, 1100.0) * whoosh_env
    embers = crackle(n, rng, rate=48.0, decay=4.2, lo=4200.0, hi=9800.0)
    embers *= np.clip((t - 0.06) / 0.04, 0.0, 1.0)
    out = whoosh * 1.15 + flame * 0.7 + embers * 0.85
    add(out, snap * 1.1 + paper * 0.55, 0.0)
    return out


BUILDERS = {
    "peachwood_whoosh.wav": peachwood_whoosh,
    "claw_slash.wav": claw_slash,
    "wood_claw_clash.wav": wood_claw_clash,
    "wood_steel_clash.wav": wood_steel_clash,
    "claw_steel_clash.wav": claw_steel_clash,
    "talisman_sear_hit.wav": talisman_sear_hit,
    "wood_flesh_hit.wav": wood_flesh_hit,
    "wood_armor_hit.wav": wood_armor_hit,
    "claw_rend_hit.wav": claw_rend_hit,
    "claw_armor_scrape.wav": claw_armor_scrape,
    "blade_armor_hit.wav": blade_armor_hit,
    "talisman_ignite.wav": talisman_ignite,
}


def band_profile(pcm: np.ndarray) -> np.ndarray:
    spec = np.abs(np.fft.rfft(pcm.astype(np.float64) * np.hanning(len(pcm))))
    freqs = np.fft.rfftfreq(len(pcm), 1.0 / SR)
    edges = (40.0, 120.0, 280.0, 700.0, 1600.0, 3500.0, 7000.0, 14000.0)
    energy = []
    for lo, hi in zip(edges, edges[1:]):
        mask = (freqs >= lo) & (freqs < hi)
        energy.append(float(np.sum(spec[mask] ** 2)))
    vector = np.array(energy, dtype=np.float64)
    total = float(vector.sum()) or 1.0
    return vector / total


def centroid(pcm: np.ndarray) -> float:
    spec = np.abs(np.fft.rfft(pcm.astype(np.float64)))
    freqs = np.fft.rfftfreq(len(pcm), 1.0 / SR)
    weight = spec ** 2
    total = float(weight.sum()) or 1.0
    return float(np.sum(freqs * weight) / total)


def assert_triple_rip(pcm: np.ndarray) -> None:
    env = np.abs(pcm.astype(np.float64))
    win = int(0.0015 * SR)
    env = np.convolve(env, np.ones(win) / win, mode="same")
    spikes = []
    for start in (0.0, 0.018, 0.036):
        a = int(start * SR)
        b = a + int(0.008 * SR)
        spikes.append(float(np.max(env[a:b])))
    gap = float(np.min(env[int(0.010 * SR):int(0.015 * SR)]))
    if min(spikes) < 4000 or gap > min(spikes) * 0.72:
        raise RuntimeError(f"claw_slash transients not staggered: spikes={spikes} gap={gap}")


def verify(paths: list[Path]) -> list[str]:
    profiles: list[np.ndarray] = []
    lines: list[str] = []
    for path in paths:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
        if (channels, width, rate) != (1, 2, SR):
            raise RuntimeError(f"{path.name} format {channels}ch {width * 8}bit {rate}Hz")
        pcm = np.frombuffer(raw, dtype="<i2")
        if len(pcm) != frames:
            raise RuntimeError(f"{path.name} truncated")
        peak = int(np.max(np.abs(pcm)))
        if peak >= 32767:
            raise RuntimeError(f"{path.name} clips at {peak}")
        db = 20.0 * math.log10(peak / 32767.0)
        if not -1.7 <= db <= -1.35:
            raise RuntimeError(f"{path.name} peak {db:.2f} dBFS, expected about -1.5")
        dc = float(pcm.astype(np.float64).mean())
        if abs(dc) > 1.5:
            raise RuntimeError(f"{path.name} DC offset {dc:.3f}")
        profile = band_profile(pcm)
        profiles.append(profile)
        lines.append(
            f"{path.name} {frames / SR:.2f}s {rate}Hz mono 16-bit "
            f"peak={db:.2f}dBFS dc={dc:.3f} centroid={centroid(pcm):.0f}Hz "
            f"bands={np.round(profile, 2).tolist()}"
        )
    worst = 0.0
    worst_pair = ("", "")
    for i in range(len(profiles)):
        for j in range(i + 1, len(profiles)):
            a, b = profiles[i], profiles[j]
            sim = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))
            if sim > worst:
                worst = sim
                worst_pair = (paths[i].name, paths[j].name)
    lines.append(f"max spectral cosine {worst:.3f} between {worst_pair[0]} and {worst_pair[1]}")
    if worst > 0.93:
        raise RuntimeError(f"sounds too similar ({worst:.3f}): {worst_pair}")
    claw = next(path for path in paths if path.name == "claw_slash.wav")
    with wave.open(str(claw), "rb") as handle:
        claw_pcm = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    assert_triple_rip(claw_pcm)
    flesh = next(path for path in paths if path.name == "wood_flesh_hit.wav")
    with wave.open(str(flesh), "rb") as handle:
        flesh_pcm = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    flesh_bands = band_profile(flesh_pcm)
    if float(flesh_bands[5] + flesh_bands[6]) > 0.12:
        raise RuntimeError(f"wood_flesh_hit still has a metal-range tail {flesh_bands}")
    return lines


def build_all() -> list[str]:
    paths: list[Path] = []
    for index, (name, seconds) in enumerate(SOUNDS):
        rng = np.random.default_rng(16_440 + index * 97)
        samples = BUILDERS[name](rng, n_of(seconds))
        if len(samples) != n_of(seconds):
            raise RuntimeError(f"{name} length {len(samples)} != {n_of(seconds)}")
        pcm = finalize(samples)
        paths.append(write_wav(name, pcm))
    return verify(paths)


if __name__ == "__main__":
    for line in build_all():
        print(line)
