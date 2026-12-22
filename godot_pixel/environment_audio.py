"""Deterministic stereo Foley for world interactions, synthesized at stage build time."""
from __future__ import annotations

from pathlib import Path
import wave

import numpy as np

SR = 48_000
# Duration, mix gain and noise seed. Keep the ignition below the existing impact layer.
_CUES = {"glass_break": (1.32, .86, 137), "splash": (.72, .74, 319), "flare": (.94, .66, 571),
         "grit": (.38, .39, 721)}


def _noise(rng, n, low, high):
    """Unit RMS noise with gently rolled band edges."""
    hz = np.fft.rfftfreq(n, 1 / SR)
    spectrum = np.fft.rfft(rng.standard_normal(n))
    spectrum *= (1 - np.exp(-(hz / low)**2)) * np.exp(-(hz / high)**4)
    y = np.fft.irfft(spectrum, n)
    return y / max(y.std(), 1e-9)


def _synthesize(kind, seed, pan):
    rng = np.random.default_rng(seed)
    t = np.arange(round(SR * _CUES[kind][0])) / SR
    n = len(t)
    stereo = np.zeros((n, 2))

    def layer(signal, start=0., spread=0.):
        i = round(start * SR)
        stop = min(n, i + len(signal))
        position = np.clip(pan + spread, -.85, .85)
        stereo[i:stop] += signal[:stop-i, None] * np.sqrt([1-position, 1+position])

    if kind == "glass_break":
        # Panel flex, fracture, then a cascade of progressively smaller shards.
        layer(.58 * _noise(rng, n, 110, 850) * np.exp(-42*t))
        layer(.42 * _noise(rng, n, 1600, 9400) * np.exp(-16*t))
        for _ in range(94):
            delay = .006 + rng.random()**2 * 1.03
            f = rng.uniform(1250, 4400) + delay * 1600
            u = t[:12000]
            ring = np.sin(2*np.pi*f*u) + .39*np.sin(2*np.pi*1.73*f*u)
            grain = ring * np.exp(-u * rng.uniform(27, 88))
            layer(grain * rng.uniform(.07, .26) * np.exp(-1.7*delay), delay, rng.uniform(-.48, .48))
    elif kind == "splash":
        # A low slap, displaced water, and a spray of rising bubble resonances.
        layer(.67 * _noise(rng, n, 65, 470) * np.exp(-29*t))
        layer(.38 * _noise(rng, n, 370, 4100) * (1-np.exp(-64*t)) * np.exp(-9*t))
        for _ in range(75):
            delay = rng.uniform(.015, .52)
            u = t[:3600]
            f = rng.uniform(410, 2550)
            drop = np.sin(2*np.pi*f*(u+4*u*u)) * np.exp(-u*rng.uniform(76, 180))
            layer(drop * rng.uniform(.07, .32) * np.exp(-3*delay), delay, rng.uniform(-.5, .5))
    elif kind == "grit":
        layer(.43 * _noise(rng, n, 90, 860) * np.exp(-26*t))
        for _ in range(26):
            delay = .008 + .28 * rng.random()**2
            grain = _noise(rng, 1100, 900, 4800) * np.exp(-t[:1100]*210)
            layer(grain * .32 * np.exp(-6*delay), delay, rng.uniform(-.36, .36))
    else:
        # Snap of paper, expanding flame front, then small isolated ember pops.
        layer(.64 * _noise(rng, n, 900, 7500) * np.exp(-93*t))
        layer(.45 * _noise(rng, n, 80, 720) * (1-np.exp(-86*t)) * np.exp(-6*t))
        layer(.32 * np.sin(2*np.pi*(61*t + 5*(1-np.exp(-24*t)))) * np.exp(-14*t))
        for _ in range(48):
            delay = rng.uniform(.032, .75)
            pop = _noise(rng, 880, 1300, 8300) * np.exp(-t[:880]*350)
            layer(pop * rng.uniform(.08, .32) * np.exp(-2.6*delay), delay, rng.uniform(-.4, .4))

    # Short asymmetrical reflections add width without delaying the direct onset.
    for channel, lag in enumerate((721, 1123)):
        stereo[lag:, channel] += .14 * stereo[:-lag, channel]
    stereo = np.tanh(stereo * 1.6)
    stereo[:48] *= np.linspace(0, 1, 48)[:, None]
    stereo[-960:] *= np.linspace(1, 0, 960)[:, None]
    return (stereo * (29000 / np.max(np.abs(stereo)))).astype("<i2")


def add_environment_audio(stage, out_dir):
    """Replace only our own cues. Coordinates are world pixels, frames are absolute."""
    folder = Path(out_dir) / "environment_audio"
    tracks = [track for track in stage.get("audio_tracks", []) if track.get("role") != "environment_foley"]
    fps = stage.get("fps", 24)
    for shot in stage.get("shots", []):
        for event in shot.get("interactions", []):
            kind, frame = event.get("kind"), event.get("frame")
            if kind not in _CUES or not isinstance(frame, int) or not 0 <= frame < stage["total_frames"]:
                continue
            _, volume, seed = _CUES[kind]
            if event.get("light"):
                volume *= .23
            pan = 0.
            if "x" in event:
                from qc.stage_visibility import _pose, _window
                poses = {actor["id"]: _pose(actor, frame, shot) for actor in shot.get("actors", [])}
                left, _, width, _ = _window(shot, frame, (4096, 4096), poses)
                screen_x = (event["x"] - left) * 320 / width
                pan = float(np.clip((screen_x - 160) / 320, -.5, .5))
            name = f"{kind}_{frame}_{round(pan * 100):+d}.wav"
            folder.mkdir(parents=True, exist_ok=True)
            pcm = _synthesize(kind, seed + frame, round(pan, 2))
            with wave.open(str(folder / name), "wb") as wav:
                wav.setparams((2, 2, SR, 0, "NONE", ""))
                wav.writeframes(pcm.tobytes())
            tracks.append({"file": f"{folder.name}/{name}", "role": "environment_foley",
                           "start_ms": round(frame * 1000 / fps), "volume": volume})
    stage["audio_tracks"] = tracks
    return stage
