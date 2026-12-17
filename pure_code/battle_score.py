"""Tempo, Foley, brass pads, combat percussion and per-hit transients."""
from siege_plan import CUTS, cues, KINDS
import numpy as np


def _pad(put, when, hz, dur, vol, pan=0.0):
    R = 44100
    n = max(1, int(R * dur))
    x = np.arange(n, dtype=np.float32) / R
    p = 6.2831853 * hz * x
    wave = (
        0.62 * np.sin(p)
        + 0.24 * np.sin(p * 2.004) * np.exp(-1.1 * x)
        + 0.14 * np.sin(p * 0.996)
        + 0.08 * np.sin(p * 3.0) * np.exp(-2.2 * x)
    )
    env = (1.0 - np.exp(-18.0 * x)) * np.exp(-1.45 * x / max(dur, 0.2)) * np.minimum(1.0, (dur - x) * 12.0)
    put(when, wave * env * vol, pan)


def _kick(put, when, vol=0.22):
    R = 44100
    x = np.arange(int(R * 0.28), dtype=np.float32) / R
    f = 31.0 + 27.0 * np.exp(-x * 26.0)
    phase = 6.2831853 * np.cumsum(f) / R
    put(when, np.sin(phase) * np.exp(-x * 13.0) * (1.0 - np.exp(-260.0 * x)) * vol, 0.0)


def battle(cam, t, dur, tone, put, noise, wind, x):
    zone, index, mode, _, _ = CUTS[cam]
    fast = mode in KINDS or mode in ('salvo', 'bank', 'hunt', 'fire', 'strike', 'burst', 'dive', 'volley')
    beat = 0.375 if fast else 0.625
    base = [73.42, 65.41, 58.27, 55.0, 49.0, 55.0, 58.27, 65.41, 73.42][zone]
    notes = (0, 7, 12, 15, 14, 12, 7, 5) if zone != 8 else (0, 4, 7, 12, 16, 19, 14, 12)
    _pad(put, t, base, dur, 0.068 if zone == 8 else 0.056, -0.18)
    _pad(put, t + 0.08, base * (1.25 if zone == 8 else 1.5), max(0.5, dur - 0.1), 0.042, 0.18)
    for j in range(int(dur / beat)):
        when = t + j * beat
        h = base * 2 ** (notes[(j + index) % 8] / 12)
        tone(when, h * (2 if index % 3 else 1), 0.043, 0.91, 0.38 * np.sin(j * 1.35))
        if j % 4 == 0:
            tone(when, base, 0.095, beat * 4)
            tone(when, 1.5 * base, 0.045, beat * 3)
        if fast:
            _kick(put, when, 0.19 if j % 2 == 0 else 0.11)
            if j % 2 == 1:
                put(when, noise[:4300] * np.exp(-x[:4300] * 48) * 0.068, 0.12)
    if mode not in KINDS:
        put(t, 0.18 * wind + 0.034 * np.sin(6.283 * (139 * x - 5 * x * x)) * np.sin(np.pi * x / dur) ** 2)
    if mode=='drift':
        from siege_plan import LAND
        for delay,gain in [(0,1),(.36,.34),(.54,.12)]:
            when=t+dur*LAND+delay
            _kick(put,when,.39*gain)
            put(when,wind*1.64*gain*np.exp(-x*6))
            put(when,noise*.14*gain*np.exp(-x*56))
            tone(when,48,.25*gain,1.42)
    for j, rel in enumerate(cues(mode, dur, zone * 10 + index)):
        pan = (-1) ** j * 0.42
        when = t + rel
        if mode in KINDS:
            heavy=mode in ('kick','slam','crack','drop','sweep')
            parry=mode in ('cross','block','counter') and j%2==0
            strength=1.15 if heavy else (.55 if mode=='combo' else .86)
            pitch=40 if heavy else (132 if parry else 68+j*8)
            phase=2*np.pi*np.cumsum(pitch+126*np.exp(-x*39))/44100
            put(when,.34*strength*np.sin(phase)*np.exp(-x*(5 if heavy else 17)),pan*.45)
            put(when,wind*1.1*strength*np.exp(-x*12),pan)
            put(when,noise*.14*strength*np.exp(-x*71),pan)
            if parry:
                for f in (984,1541,2423):tone(when,f+j*67,.036,.71,-pan)
            if mode not in ('drop','crack') and not (mode=='combo' and j%2):
                put(when-.19,wind*.66*np.exp(-((x-.116)/(.082 if heavy else .043))**2),-pan)
            if heavy:
                for r in range(6):
                    put(when+.045+.013*r*r,noise[:2205]*.046*np.exp(-x[:2205]*105),(-1)**r*.63)
            continue
        metal = mode in KINDS
        _kick(put, when, 0.24)
        tone(when, 49 + 8 * (j % 3), 0.32, 0.74, pan)
        tone(when, 837 if metal else 118, 0.104, 0.39, -pan)
        tone(when, 1361 if metal else 242, 0.058, 0.62, pan)
        put(when, noise * 0.195 * np.exp(-x * (25 if metal else 11)), pan)
        put(when - 0.19, wind * 0.75 * np.exp(-((x - 0.12) / 0.055) ** 2), -pan)
