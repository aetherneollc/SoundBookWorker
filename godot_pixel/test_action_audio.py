"""Audio direction regressions. No asset library or online services needed."""
from copy import deepcopy
from pathlib import Path
import math
import struct
import subprocess
import sys
import wave

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from action_audio import mix_cues
from render_pixel_story import audio_mix, find_ffmpeg


def cue(name, at=1000, **kwargs):
    return dict(file=f"pixel_library/sfx/{name}.wav", start_ms=at, **kwargs)


def test_duplicate_sfx_use_strongest_and_speech_is_untouched():
    speech = cue("whoosh", role="speech")
    tracks = [cue("whoosh", volume=.3), cue("whoosh", volume=.7), speech, speech]
    original = deepcopy(tracks)
    mixed = list(mix_cues(tracks))
    assert tracks == original
    assert mixed[0][0]["volume"] == .7
    assert mixed[1:] == [(speech, ""), (speech, "")]


def test_flurry_stays_on_time_and_finisher_gets_space():
    tracks = [cue("wood_claw_clash", at) for at in (1000, 1420, 1840, 2260)]
    tracks += [cue("impact_boom", 2260, volume=.85), cue("rain_loop", 500, loop=True)]
    mixed = list(mix_cues(tracks))
    assert mixed == list(mix_cues(tracks))
    assert [t for t, fx in mixed] == tracks
    assert "asetrate" in mixed[1][1]
    assert mixed[-1][1].count("between(t") == 2
    assert "between(t,0.220,1.220)" in mixed[-1][1]
    assert "between(t,1.480,2.480)" in mixed[-1][1]


@pytest.mark.parametrize("stream", [True, False])
def test_ffmpeg_duck_recovers_with_no_change_to_duration(tmp_path, stream):
    try:
        ffmpeg = find_ffmpeg()
    except (SystemExit, RuntimeError) as exc:
        pytest.skip(str(exc))
    (tmp_path / "pixel_library/sfx").mkdir(parents=True)
    music = {"file": "music.wav", "role": "music", "start_ms": 0}
    contact = cue("wood_claw_clash")
    for track, level, samples in ((music, 4096, 96000), (contact, 0, 2400)):
        with wave.open(str(tmp_path / track["file"]), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", ""))
            wav.writeframes(b"".join(struct.pack("<h", int(level * math.sin(i * .1))) for i in range(samples)))
    inputs, filters = audio_mix({"total_frames": 48, "audio_tracks": [music, contact]},
                                tmp_path, stream_delays=stream)
    data = subprocess.check_output([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=s=8x8:d=1",
                                    *inputs, "-filter_complex", filters, "-map", "[mix]", "-ac", "1", "-f", "s16le", "-"])
    assert len(data) == 2 * 48000 * 2
    def peak(at):
        return max(struct.unpack_from("<1920h", data, int(at * 48000) * 2))
    assert peak(1) < peak(.3) * .35
    assert peak(1.9) == pytest.approx(peak(.3), rel=.02)
