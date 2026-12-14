"""Mix choreography for the renderer. Leave authored cue times and voices intact."""
from pathlib import PurePosixPath


def _effect(track):
    path = PurePosixPath(str(track["file"]).replace("\\", "/"))
    if track.get("role") in ("speech", "music") or track.get("loop"):
        return ""
    return path.stem if path.parent.name == "sfx" else ""


def _duck(track, accents):
    """Pull back the bed before an accent, then let it recover behind the tail."""
    start = track["start_ms"]
    end = track.get("end_ms")
    chain = ""
    # Short local expressions avoid a deeply nested parser tree in long episodes.
    for at in accents:
        if at + 720 <= start or (end is not None and at - 280 >= end):
            continue
        t = (at - start) / 1000
        # 210 ms descent, hold from -70 ms through +100 ms, 620 ms recovery.
        chain += (f",volume='1-0.74*clip(min((t-({t - .28:.3f}))/.21,"
                  f"(({t + .72:.3f})-t)/.62),0,1)':eval=frame:"
                  f"enable='between(t,{t - .28:.3f},{t + .72:.3f})'")
    return chain


def mix_cues(tracks):
    """Collapse coincident duplicate SFX, vary repeated hits, reserve bass for payoffs."""
    unique = {}
    candidates = {}
    for i, track in enumerate(tracks):
        effect, at = _effect(track), track["start_ms"]
        key = (track["file"], at, track.get("end_ms")) if effect else i
        gain = float(track.get("volume", 1))
        if key not in unique or gain > float(unique[key].get("volume", 1)):
            unique[key] = track
        if gain <= 0:
            continue
        if effect == "impact_boom" or effect.endswith(("_hit", "_clash")):
            # A large bass layer indicates a finishing contact, even within a flurry.
            candidates[at] = max(candidates.get(at, 0), gain if effect == "impact_boom" else .01)

    accents = []
    previous = -10000
    for at, weight in sorted(candidates.items()):
        if at - previous >= 2400 or weight >= .7:
            if accents and at - accents[-1] < 1000:
                if weight > candidates[accents[-1]]:
                    accents[-1] = at
            else:
                accents.append(at)
        previous = at

    counts = {}
    for track in unique.values():
        effect = _effect(track)
        processing = ""
        if track.get("role") == "music" or (track.get("loop") and track.get("role") != "speech"):
            processing = _duck(track, accents)
        elif effect == "impact_boom":
            # These long, hot samples otherwise cover the next contact and dialogue.
            processing = ",volume=0.74" if track["start_ms"] in accents else ",volume=0.44"
        elif effect.endswith(("_clash", "_slash", "_whoosh", "_hit")) or effect == "whoosh":
            n = counts.get(effect, 0)
            counts[effect] = n + 1
            # Deterministic, onset-preserving timbre variation on repeated one-shots.
            rate = (48000, 49920, 46560, 48960, 45600)[n % 5]
            if rate != 48000 and track.get("end_ms") is None:
                processing = f",asetrate={rate},aresample=48000"
            if effect == "whoosh":
                processing += ",volume=0.62"
            elif effect.endswith("_clash") and track["start_ms"] not in accents:
                processing += f",volume={(.87, 1, .74, .94)[n % 4]}"
        yield track, processing
