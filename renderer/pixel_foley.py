"""Compile authored Pixel sound cues into one sample-synchronized mono stem."""

from __future__ import annotations

from array import array
import hashlib
import json
import math
from pathlib import Path
import random
import sys
from tempfile import NamedTemporaryFile
import wave


SAMPLE_RATE = 24_000
# Offset, decay, resonant frequency, and transient gain for each mechanical sound.
CUES = {
    "recorder_button": [(0.0, 0.013, 1350, 0.24), (0.031, 0.010, 760, 0.11)],
    "recorder_handoff": [(0.0, 0.035, 290, 0.11), (0.041, 0.035, 710, 0.15)],
    "light_switch": [(0.0, 0.009, 980, 0.22), (0.014, 0.014, 560, 0.19)],
    "door_knock": [(0.0, 0.042, 153, 0.35), (0.089, 0.043, 175, 0.29)],
}


def _number(value, label, *, upper_inclusive):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or value > 1 or (not upper_inclusive and value == 1)):
        interval = "[0, 1]" if upper_inclusive else "[0, 1)"
        raise ValueError(f"{label} must be a number in {interval}")
    return value


def _sample(cue, seed):
    transients = CUES[cue]
    length = math.ceil(max(offset + decay * 6 for offset, decay, _, _ in transients) * SAMPLE_RATE)
    out = [0] * length
    rng = random.Random(seed)
    for offset, decay, frequency, gain in transients:
        first = round(offset * SAMPLE_RATE)
        for n in range(min(length - first, round(decay * 6 * SAMPLE_RATE))):
            t = n / SAMPLE_RATE
            noise = rng.uniform(-1, 1)
            tone = math.sin(math.tau * frequency * t) + .22 * math.sin(math.tau * frequency * 1.7 * t)
            envelope = math.exp(-t / decay)
            out[first + n] += round(32767 * gain * envelope * (.68 * tone + .32 * noise))
    return out


def compile_foley(shots, spans, total_frames, fps, media_root):
    """Return one audio track, or None for episodes with no authored cues."""
    cues = []
    for index, (shot, (start, end)) in enumerate(zip(shots, spans), 1):
        sound = shot["pixel"].get("sound", [])
        label = f"shot {index} pixel.sound"
        if not isinstance(sound, list) or len(sound) > 8:
            raise ValueError(f"{label} must be a list with at most eight cues")
        for cue in sound:
            name = cue.get("cue") if isinstance(cue, dict) else None
            if not isinstance(name, str) or name not in CUES:
                raise ValueError(f"{label} has an unsupported cue: {name!r}")
            at = _number(cue.get("at"), f"{label} at", upper_inclusive=False)
            volume = _number(cue.get("volume", .7), f"{label} volume", upper_inclusive=True)
            cues.append((start + int((end - start) * at), name, volume))
    if not cues:
        return None
    digest = hashlib.sha256(json.dumps([1, fps, total_frames, cues]).encode()).hexdigest()[:20]
    relative = f"pixel-foley-{digest}.wav"
    dest = Path(media_root) / relative

    impact = []
    for seed, (frame, name, volume) in enumerate(sorted(cues)):
        sample = [round(x * volume) for x in _sample(name, seed)]
        impact.append((round(frame * SAMPLE_RATE / fps), sample))
    frames = min(round(total_frames * SAMPLE_RATE / fps), max(start + len(sample) for start, sample in impact))
    next_impact = 0
    live = []
    with NamedTemporaryFile(dir=dest.parent, prefix=".pixel-foley-", delete=False) as temp:
        tmp = Path(temp.name)
    try:
        with wave.open(str(tmp), "wb") as stream:
            stream.setparams((1, 2, SAMPLE_RATE, frames, "NONE", "not compressed"))
            for begin in range(0, frames, SAMPLE_RATE):
                end = min(frames, begin + SAMPLE_RATE)
                while next_impact < len(impact) and impact[next_impact][0] < end:
                    live.append(impact[next_impact])
                    next_impact += 1
                if not live:
                    stream.writeframesraw(bytes((end - begin) * 2))
                    continue
                block = [0] * (end - begin)
                for offset, sample in live:
                    for i in range(max(begin, offset), min(end, offset + len(sample))):
                        block[i - begin] += sample[i - offset]
                live = [(offset, sample) for offset, sample in live if offset + len(sample) > end]
                pcm = array("h", (max(-32768, min(32767, x)) for x in block))
                if sys.byteorder != "little":
                    pcm.byteswap()
                stream.writeframesraw(pcm.tobytes())
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"file": relative, "start_ms": 0, "volume": 1}
