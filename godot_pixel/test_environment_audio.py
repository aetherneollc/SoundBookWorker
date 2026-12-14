"""Regression coverage for event synchronization, asset generation and stereo imaging."""
import sys
from pathlib import Path
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from environment_audio import add_environment_audio


def _pcm(path):
    with wave.open(str(path), "rb") as stream:
        assert (stream.getnchannels(), stream.getframerate(), stream.getsampwidth()) == (2, 48000, 2)
        return np.frombuffer(stream.readframes(stream.getnframes()), "<i2").reshape(-1, 2)


def test_foley_uses_absolute_frames_and_preserves_authored_tracks(tmp_path):
    voice = {"role": "speech", "file": "voice/intro.wav", "start_ms": 0}
    events = [{"kind": kind, "frame": frame, "x": x, "y": 240}
              for kind, frame, x in [("glass_break", 25, 80), ("splash", 40, 240),
                                     ("flare", 50, 160), ("unrelated", 56, 0),
                                     ("flare", 60, 0), ("splash", -1, 0)]]
    stage = {"fps": 24, "total_frames": 60, "audio_tracks": [voice],
             "shots": [{"start_frame": 24, "camera": {"landscape": {"x": 80, "zoom": 2}},
                        "interactions": events}]}
    assert add_environment_audio(stage, tmp_path) is stage
    assert stage["audio_tracks"][0] == voice
    tracks = stage["audio_tracks"][1:]
    assert [track["start_ms"] for track in tracks] == [1042, 1667, 2083]
    sound = [_pcm(tmp_path / track["file"]) for track in tracks]
    for x in sound:
        assert abs(x).max() <= 29000 and abs(x[:2400]).max() > 10000
        assert not x[0].any() and not x[-1].any()
        assert np.std(x[:4800]) > np.std(x[-4800:]) * 3
    assert sound[0][:,0].std() > sound[0][:,1].std()
    assert sound[1][:,0].std() < sound[1][:,1].std()
    add_environment_audio(stage, tmp_path)
    assert stage["audio_tracks"] == [voice, *tracks]
    for source, track in zip(sound, tracks):
        np.testing.assert_array_equal(source, _pcm(tmp_path / track["file"]))
    events.clear()
    add_environment_audio(stage, tmp_path)
    assert stage["audio_tracks"] == [voice]


def test_foley_varies_by_frame_but_is_reproducible(tmp_path):
    stage = {"fps": 30, "total_frames": 90,
             "shots": [{"interactions": [{"kind": "splash", "frame": f} for f in (0, 45)]}]}
    a, b = add_environment_audio(stage, tmp_path)["audio_tracks"]
    assert a["start_ms"] == 0 and b["start_ms"] == 1500
    assert not np.array_equal(_pcm(tmp_path / a["file"]), _pcm(tmp_path / b["file"]))
