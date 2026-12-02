#!/usr/bin/env python3
"""Frame clock, subtitles, and voice-locked timing shared by both renderers.

``prepare_remotion`` and ``prepare_stage`` have to agree on when a line starts,
how long a shot stays up, and which mouth shape is open. The arithmetic lives
here so the Remotion props and the Godot ``stage.json`` describe the same cut.
"""
from __future__ import annotations

import re
from pathlib import Path

try:
    from render import media_duration, subtitle_chunks
    from voice_cues import speech_cues
except ImportError:  # ``python -m unittest`` loads this module as part of the package.
    from renderer.render import media_duration, subtitle_chunks
    from renderer.voice_cues import speech_cues


def frame(seconds: float, fps: int) -> int:
    return max(0, round(seconds * fps))


def shot_duration_frames(seconds: float, fps: int) -> int:
    """The per-shot frame count ``prepare_remotion`` has always written into props."""
    return max(1, frame(min(300, max(.25, float(seconds))), fps))


def parse_srt(path: Path, offset: float, fps: int) -> list[dict]:
    def secs(value: str) -> float:
        h, m, s, ms = map(int, re.split('[:,]', value))
        return 3600 * h + 60 * m + s + ms / 1000
    cues = []
    for block in re.split(r'\n\s*\n', path.read_text(encoding='utf-8-sig')):
        match = re.search(r'(\d\d:\d\d:\d\d,\d{3})\s*-->\s*(\d\d:\d\d:\d\d,\d{3})', block)
        if match:
            content = block[match.end():].strip()
            if content:
                cues.append({'from': frame(offset + secs(match[1]), fps),
                             'to': frame(offset + secs(match[2]), fps), 'text': content})
    return cues


def intro_lead_seconds(doc: dict) -> float:
    """Silent (or voiced) hold before the first story shot. Same rule as Remotion."""
    if doc.get('skip_intro') is True:
        return 0
    intro_voice = Path(doc['intro_voice_file']) if doc.get('intro_voice_file') else None
    if intro_voice and doc.get('episode_title'):
        return max(2.8, media_duration(intro_voice) + .65)
    if doc.get('episode_title'):
        return 2.8
    return 0


def _append_line_captions(
    captions: list[dict],
    track: dict,
    start: float,
    fps: int,
) -> None:
    duration = float(track['_duration'])
    chunks = subtitle_chunks(str(track.get('caption_text', '')), str(track.get('speaker', '')))
    total = sum(max(1, len(chunk.replace(' ', ''))) for chunk in chunks) or 1
    offset = 0.0
    for chunk in chunks:
        length = duration * max(1, len(chunk.replace(' ', ''))) / total
        captions.append({
            'from': frame(start + offset, fps),
            'to': frame(start + offset + length, fps),
            'text': chunk,
        })
        offset += length


def _authored_shot_lengths(scene_shots: list[dict]) -> list[float]:
    return [max(.25, float(shot.get('duration', 4))) for shot in scene_shots]


def _scheduled_voice_starts(voices: list[dict]) -> list[float] | None:
    """Absolute starts, when the manifest actually scheduled the lines.

    A voice-locked life export parks every local TTS line at ``start_ms: 0``
    because the file does not exist yet. That is not a schedule. A real one
    has increasing non-zero starts.
    """
    if len(voices) < 2:
        return None
    starts: list[float] = []
    for track in voices:
        raw = track.get('start_ms')
        if raw is None:
            return None
        starts.append(max(0.0, float(raw) / 1000))
    if max(starts) <= 0 or max(starts) - min(starts) < 0.05:
        return None
    if any(later < earlier - 0.02 for earlier, later in zip(starts, starts[1:])):
        return None
    return starts


def _fit_shots(scene_shots: list[dict], authored: list[float], scene_duration: float) -> None:
    """Keep authored shot lengths, or scale them up when the voice runs longer."""
    planned = sum(authored) or 1
    if scene_duration <= planned + 0.05:
        for shot, duration in zip(scene_shots, authored):
            shot['duration'] = duration
        return
    for shot, duration in zip(scene_shots, authored):
        shot['duration'] = max(.25, scene_duration * duration / planned)


def _pack_scene_to_voice(
    scene_voices: list[dict],
    scene_shots: list[dict],
    captions: list[dict],
    *,
    cursor: float,
    fps: int,
) -> float:
    """The historical voice lock: measured lines, 0.28s gaps, shots follow audio."""
    local = 0.0
    for track in scene_voices:
        duration = track['_duration']
        track['start_ms'] = round((cursor + local) * 1000)
        _append_line_captions(captions, track, cursor + local, fps)
        local += duration + .28
    scene_duration = max(.25, local - .28 + .65)
    if len(scene_voices) == len(scene_shots) and len(scene_shots) > 1:
        for index, (shot, track) in enumerate(zip(scene_shots, scene_voices)):
            shot['duration'] = track['_duration'] + (.65 if index == len(scene_shots) - 1 else .28)
    else:
        planned = sum(max(.25, float(shot.get('duration', 4))) for shot in scene_shots) or 1
        for shot in scene_shots:
            shot['duration'] = max(.25, scene_duration * max(.25, float(shot.get('duration', 4))) / planned)
    return scene_duration


def _hold_authored_scene(
    scene_voices: list[dict],
    scene_shots: list[dict],
    captions: list[dict],
    *,
    cursor: float,
    fps: int,
) -> float | None:
    """Keep a long life scene on its authored span when the voice is faster.

    Returns the scene length, or None when the recorded lines do not fit and
    the caller should pack to the audio instead. Explicit ``start_ms`` values
    are kept. Lines that all arrived at 0 are spread across the same span.
    """
    authored = _authored_shot_lengths(scene_shots)
    authored_sum = sum(authored) or 0.25
    scheduled = _scheduled_voice_starts(scene_voices)
    tail = 0.65
    if scheduled is not None:
        for track, start in zip(scene_voices, scheduled):
            _append_line_captions(captions, track, start, fps)
        last_end = max(start + float(track['_duration']) for track, start in zip(scene_voices, scheduled))
        scene_duration = max(authored_sum, last_end - cursor + tail)
        _fit_shots(scene_shots, authored, scene_duration)
        return scene_duration
    audio_sum = sum(float(track['_duration']) for track in scene_voices)
    gaps = len(scene_voices) - 1
    packed = audio_sum + 0.28 * gaps
    if authored_sum <= packed + tail + 0.05:
        return None
    gap = 0.28 if gaps == 0 else (authored_sum - tail - audio_sum) / gaps
    if gaps and gap < 0.28:
        return None
    local = 0.0
    for index, track in enumerate(scene_voices):
        track['start_ms'] = round((cursor + local) * 1000)
        _append_line_captions(captions, track, cursor + local, fps)
        local += float(track['_duration']) + (gap if index < gaps else 0)
    _fit_shots(scene_shots, authored, authored_sum)
    return authored_sum


def build_voice_locked_timeline(
    doc: dict,
    shots: list[dict],
    tracks: list[dict],
    fps: int,
    *,
    hold_authored_span: bool = False,
    advance_silent_scenes: bool = False,
) -> tuple[float, list[dict]]:
    """Lock shot durations and voice ``start_ms`` to the recorded lines.

    Mutates ``shots`` (their ``duration``, in seconds) and the non-loop voice
    ``tracks`` (``start_ms`` and a private ``_duration``). Returns
    ``(intro_seconds, captions)``. When the manifest is not voice-locked, shot
    durations stay as authored and captions come from the SRT, if one exists.

    ``hold_authored_span`` is the long life cut. The control plane already
    wrote shot lengths that fill the 120–240s window, then asked for a
    voice lock. Measured Edge lines are often shorter than that plan. Holding
    the span keeps the cut; packing would drop the shots the manifest sent.
    """
    intro_seconds = intro_lead_seconds(doc)
    captions: list[dict] = []
    if doc.get('timeline_mode') == 'voice_locked':
        scene_order = list(dict.fromkeys(int(shot.get('scene_number', 0)) for shot in shots))
        voices = sorted(
            (track for track in tracks if track.get('scene_number') is not None and not track.get('loop')),
            key=lambda track: (int(track.get('scene_number', 0)), int(track.get('dialogue_number', 0))),
        )
        for track in voices:
            track['_duration'] = media_duration(Path(track['file']))
        cursor = intro_seconds
        for scene in scene_order:
            scene_voices = [track for track in voices if int(track['scene_number']) == scene]
            scene_shots = [shot for shot in shots if int(shot.get('scene_number', 0)) == scene]
            if not scene_voices:
                if advance_silent_scenes:
                    cursor += sum(_authored_shot_lengths(scene_shots))
                continue
            held = _hold_authored_scene(
                scene_voices, scene_shots, captions, cursor=cursor, fps=fps,
            ) if hold_authored_span else None
            if held is None:
                held = _pack_scene_to_voice(
                    scene_voices, scene_shots, captions, cursor=cursor, fps=fps,
                )
            cursor += held
    elif doc.get('subtitle'):
        captions = parse_srt(Path(doc['subtitle']['file']), intro_seconds, fps)
    return intro_seconds, captions


def track_start_seconds(track: dict, *, voice_locked: bool, intro_seconds: float) -> float:
    """Absolute start, in seconds, of one manifest audio track."""
    start = (intro_seconds if track.get('loop') else 0) if voice_locked else (
        0 if track.get('_full_length') else intro_seconds
    )
    if not track.get('loop') and track.get('start_ms') is not None:
        start = float(track['start_ms']) / 1000 + (
            0 if voice_locked or track.get('_full_length') else intro_seconds
        )
    return start


def shot_is_animated(shot: dict) -> bool:
    """True when the shot has a mouth that should follow the voice track."""
    if shot.get('cartoon') or shot.get('story_motion') or shot.get('rover') or shot.get('stage'):
        return True
    layers = shot.get('layers')
    return bool(
        isinstance(layers, dict)
        and (layers.get('mouth') or layers.get('mouth_mode') == 'led')
    )


def speech_items_for_track(
    track: dict,
    *,
    start: float,
    fps: int,
    language: str,
    animated_scenes: set[int],
) -> list[dict]:
    """Flat per-viseme items, the shape ``prepare_remotion`` puts on ``speech``.

    Rhubarb wins when ``RHUBARB_BIN`` (or a ``rhubarb`` on ``PATH``) can read the
    line. Otherwise the cues are the RMS energy fallback from ``voice_cues``.
    """
    if not track.get('file') or track.get('loop'):
        return []
    if track.get('scene_number') is None or not track.get('speaker'):
        return []
    if int(track['scene_number']) not in animated_scenes:
        return []
    items = []
    for cue in speech_cues(Path(track['file']), str(track.get('caption_text', '')), language):
        items.append({
            'from': frame(start + cue['start'], fps),
            'to': frame(start + cue['end'], fps),
            'value': cue['value'],
            'speaker': str(track['speaker']),
            'scene_number': int(track['scene_number']),
        })
    return items
