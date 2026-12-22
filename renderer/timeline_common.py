#!/usr/bin/env python3
"""Frame clock, subtitles, and voice-locked timing shared by both renderers.

``prepare_remotion`` and ``prepare_stage`` have to agree on when a line starts,
how long a shot stays up, and which mouth shape is open. The arithmetic lives
here so the Remotion props and the Godot ``stage.json`` describe the same cut.
"""
from __future__ import annotations

import json
import math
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


# Historical voice lock: a short breath between lines, then a brief hold after the last word.
VOICE_PACK_GAP = 0.28
VOICE_TAIL = 0.65
# Life films must not invent a longer pause than this between sentences.
MAX_LIFE_VOICE_GAP = 0.6
# Automatic checks allow a little frame-rounding past the 0.6s cap.
MAX_SYNTHESIZED_SILENCE = 0.8
VIRTUAL_MIN_SECONDS = 1.2
VIRTUAL_MAX_SECONDS = 3.0
VIRTUAL_OPENER_SECONDS = 1.0
_VIRTUAL_PHASES = (
    {
        'virtual_phase': 'establishing', 'motion': 'establishing', 'framing': 'wide',
        'focus_dx': 0.0, 'focus_dy': 0.0, 'zoom_from': 1.0, 'zoom_to': 1.06,
    },
    {
        'virtual_phase': 'push', 'motion': 'push', 'framing': 'medium',
        'focus_dx': -0.08, 'focus_dy': 0.05, 'zoom_from': 1.06, 'zoom_to': 1.16,
    },
    {
        'virtual_phase': 'punch', 'motion': 'punch', 'framing': 'close',
        'focus_dx': 0.10, 'focus_dy': -0.06, 'zoom_from': 1.14, 'zoom_to': 1.24,
    },
    {
        'virtual_phase': 'push', 'motion': 'whip', 'framing': 'medium',
        'focus_dx': -0.06, 'focus_dy': -0.04, 'zoom_from': 1.05, 'zoom_to': 1.13,
    },
)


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


def _coerce_word_list(value: object) -> list[dict] | None:
    """Usable ``{text, start, end}`` rows, or None when nothing can be aligned."""
    if isinstance(value, dict):
        value = value.get('words')
    if not isinstance(value, list):
        return None
    words: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        text = str(item.get('text') or '').strip()
        if not text or 'start' not in item or 'end' not in item:
            continue
        try:
            start = float(item['start'])
            end = float(item['end'])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(start) or not math.isfinite(end):
            continue
        words.append({'text': text, 'start': start, 'end': end})
    return words or None


def _absolute_audio_path(track: dict) -> Path | None:
    raw = track.get('file')
    if not raw:
        return None
    audio = Path(str(raw))
    if not audio.is_absolute():
        audio = Path.cwd() / audio
    return audio


def _existing_file(path: Path) -> Path | None:
    try:
        if path.is_file():
            return path
    except OSError:
        return None
    return None


def _resolve_word_timings_path(raw: str, track: dict) -> Path | None:
    """Find a sidecar even when the manifest stored a project-relative path.

    Synthesis writes ``media/tts/<stem>.words.json`` beside the wav and stores
    that project-relative pointer. The file next to the wav wins, then the
    working directory, then the wav's parent folders.
    """
    given = Path(raw)
    if given.is_absolute():
        return _existing_file(given)
    audio = _absolute_audio_path(track)
    if audio is not None and given.name not in {'', '.', '..'}:
        try:
            sibling = _existing_file(audio.with_name(given.name))
        except (OSError, ValueError):
            sibling = None
        if sibling is not None:
            return sibling
    found = _existing_file(Path.cwd() / given)
    if found is not None:
        return found
    if audio is None:
        return None
    base = audio.parent
    for _ in range(12):
        found = _existing_file(base / given)
        if found is not None:
            return found
        if base.parent == base:
            break
        base = base.parent
    return None


def _sidecar_word_timings(track: dict) -> list[dict] | None:
    """Read ``word_timings_file``. A missing or broken file leaves the cue without words."""
    raw = track.get('word_timings_file')
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    path = _resolve_word_timings_path(text, track)
    if path is None:
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None
    return _coerce_word_list(payload)


def _line_word_timings(track: dict) -> list[dict] | None:
    """Inline ``word_timings`` win. The sidecar is only the fallback."""
    inline = _coerce_word_list(track.get('word_timings'))
    if inline:
        return inline
    return _sidecar_word_timings(track)


def _align_caption_tokens():
    """Lazy import. ``synthesize`` pulls in mux and must not import this module."""
    try:
        from synthesize import align_caption_tokens
    except ImportError:
        from renderer.synthesize import align_caption_tokens
    return align_caption_tokens


def _append_line_captions(
    captions: list[dict],
    track: dict,
    start: float,
    fps: int,
) -> None:
    duration = float(track['_duration'])
    chunks = subtitle_chunks(str(track.get('caption_text', '')), str(track.get('speaker', '')))
    total = sum(max(1, len(chunk.replace(' ', ''))) for chunk in chunks) or 1
    spoken = _line_word_timings(track)
    align = _align_caption_tokens() if spoken else None
    offset = 0.0
    for chunk in chunks:
        length = duration * max(1, len(chunk.replace(' ', ''))) / total
        cue = {
            'from': frame(start + offset, fps),
            'to': frame(start + offset + length, fps),
            'text': chunk,
        }
        # No timings: leave ``words`` off so video.tsx estimates the cue itself.
        if align is not None:
            words = align(chunk, spoken, offset, offset + length)
            if words:
                cue['words'] = words
        captions.append(cue)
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


def _scale_shots_to(scene_shots: list[dict], authored: list[float], scene_duration: float) -> float:
    """Resize shots to ``scene_duration``, including when the voice is the shorter one."""
    planned = sum(authored) or 1.0
    if not scene_shots:
        return scene_duration
    for shot, duration in zip(scene_shots, authored):
        shot['duration'] = max(.25, scene_duration * duration / planned)
    return sum(float(shot['duration']) for shot in scene_shots) or scene_duration


def _compress_line_starts(starts: list[float], durations: list[float], max_gap: float) -> list[float]:
    """Pull later lines forward until each pause after the previous word is <= ``max_gap``."""
    if not starts:
        return []
    capped = [starts[0]]
    for index in range(1, len(starts)):
        previous_end = capped[index - 1] + durations[index - 1]
        desired = starts[index]
        if desired - previous_end > max_gap:
            capped.append(previous_end + max_gap)
        else:
            capped.append(desired)
    return capped


def _hold_scene_within_gap(
    scene_voices: list[dict],
    scene_shots: list[dict],
    captions: list[dict],
    *,
    cursor: float,
    fps: int,
    authored: list[float],
    max_gap: float,
    tail: float,
    scheduled: list[float] | None,
) -> float:
    """Place the read with a hard pause cap and fit the pictures to that read.

    A 60s authored plate no longer stays up to absorb a short line. A read that
    runs past the plan still lengthens the scene.
    """
    durations = [float(track['_duration']) for track in scene_voices]
    if scheduled is not None:
        starts = _compress_line_starts(scheduled, durations, max_gap)
        # Manifest times are absolute. Slide the whole scene onto the cursor
        # so a later scene parked at 60s does not leave a hole. Pauses inside
        # the scene were already capped. Captions use the same starts.
        origin = starts[0]
        starts = [cursor + (start - origin) for start in starts]
        placed: list[float] = []
        for track, start in zip(scene_voices, starts):
            start_ms = round(start * 1000)
            placed.append(start_ms / 1000.0)
            track['start_ms'] = start_ms
            _append_line_captions(captions, track, placed[-1], fps)
        last_end = max(start + duration for start, duration in zip(placed, durations))
        scene_duration = max(.25, last_end - cursor + tail)
        return _scale_shots_to(scene_shots, authored, scene_duration)
    gap = min(VOICE_PACK_GAP, max_gap)
    gaps = max(0, len(scene_voices) - 1)
    local = 0.0
    for index, track in enumerate(scene_voices):
        track['start_ms'] = round((cursor + local) * 1000)
        _append_line_captions(captions, track, cursor + local, fps)
        local += float(track['_duration']) + (gap if index < gaps else 0.0)
    return _scale_shots_to(scene_shots, authored, max(.25, local + tail))


def _hold_authored_scene(
    scene_voices: list[dict],
    scene_shots: list[dict],
    captions: list[dict],
    *,
    cursor: float,
    fps: int,
    max_gap: float | None = None,
) -> float | None:
    """Keep a long life scene on its authored span when the voice is faster.

    Returns the scene length, or None when the recorded lines do not fit and
    the caller should pack to the audio instead. Explicit ``start_ms`` values
    are kept. Lines that all arrived at 0 are spread across the same span.

    ``max_gap`` turns the hold into a voice-length scene: pauses longer than
    the cap are closed, and a short read shortens the pictures with it.
    """
    authored = _authored_shot_lengths(scene_shots)
    authored_sum = sum(authored) or 0.25
    scheduled = _scheduled_voice_starts(scene_voices)
    tail = VOICE_TAIL
    if max_gap is not None:
        return _hold_scene_within_gap(
            scene_voices, scene_shots, captions, cursor=cursor, fps=fps,
            authored=authored, max_gap=max(0.0, float(max_gap)), tail=tail,
            scheduled=scheduled,
        )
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
    max_voice_gap: float | None = None,
) -> tuple[float, list[dict]]:
    """Lock shot durations and voice ``start_ms`` to the recorded lines.

    Mutates ``shots`` (their ``duration``, in seconds) and the non-loop voice
    ``tracks`` (``start_ms`` and a private ``_duration``). Returns
    ``(intro_seconds, captions)``. When the manifest is not voice-locked, shot
    durations stay as authored and captions come from the SRT, if one exists.

    ``hold_authored_span`` is the long life cut. The control plane wrote shot
    lengths for a 120–240s window, then asked for a voice lock. Pass
    ``max_voice_gap`` (life uses 0.6s) so a faster read shortens those plates
    instead of parking tens of seconds of silence between sentences. Omit the
    cap and the historical hold remains, which pixel stages still use. A read
    that runs past the plan still extends the scene.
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
                max_gap=max_voice_gap,
            ) if hold_authored_span else None
            if held is None:
                held = _pack_scene_to_voice(
                    scene_voices, scene_shots, captions, cursor=cursor, fps=fps,
                )
            cursor += held
    elif doc.get('subtitle'):
        captions = parse_srt(Path(doc['subtitle']['file']), intro_seconds, fps)
    return intro_seconds, captions


def _virtual_slices(total: float, *, opener: bool) -> list[float]:
    """Split a still into looks of at most 3s. The opening look may be 1.0s.

    Prefer 1.2–3.0s pieces. A length that cannot land in that window is still
    cut, so a fast-life shot never stays above the cap.
    """
    total = float(total)
    if opener and total > VIRTUAL_OPENER_SECONDS + VIRTUAL_MIN_SECONDS - 1e-6:
        head = VIRTUAL_OPENER_SECONDS
        if total - head >= VIRTUAL_MIN_SECONDS - 1e-9:
            return [head, *_virtual_slices(total - head, opener=False)]
    if total <= VIRTUAL_MAX_SECONDS + 1e-6:
        return [max(total, 0.0)]
    count = max(2, math.ceil(total / VIRTUAL_MAX_SECONDS - 1e-9))
    while count > 2 and total / count < VIRTUAL_MIN_SECONDS - 1e-9:
        count -= 1
    while total / count > VIRTUAL_MAX_SECONDS + 1e-6:
        count += 1
    span = total / count
    parts = [span] * (count - 1)
    parts.append(total - span * (count - 1))
    return parts


def _focus_value(value: object, default: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number != number:
        return default
    return number


def _state_life_shot(shot: dict) -> bool:
    """A before/after plate or label. Splitting it would replay the change."""
    life = shot.get('life')
    if not isinstance(life, dict):
        return False
    if str(life.get('motion') or '') == 'state':
        return True
    if any(life.get(key) for key in ('after_src', 'after_file', 'after_key', 'after_asset_id')):
        return True
    before = str(life.get('state_before') or '').strip()
    after = str(life.get('state_after') or '').strip()
    return bool(before and after and before != after)


def _still_life_shot(shot: dict) -> bool:
    if shot.get('pixel'):
        return False
    return not shot_is_animated(shot)


def _with_virtual_phase(shot: dict, duration: float, index: int) -> dict:
    phase = _VIRTUAL_PHASES[index % len(_VIRTUAL_PHASES)]
    cycle = index // len(_VIRTUAL_PHASES)
    nudge = 0.025 * cycle
    child = dict(shot)
    life = dict(shot['life']) if isinstance(shot.get('life'), dict) else {}
    base_x = _focus_value(life.get('focus_x'), 0.50)
    base_y = _focus_value(life.get('focus_y'), 0.46)
    # A later repeat of the same phase name still reframes, so it is not a second hard cut.
    drift = 0.03 * cycle
    life['virtual_phase'] = phase['virtual_phase']
    life['virtual_camera'] = True
    life['motion'] = phase['motion']
    life['framing'] = phase['framing']
    life['focus_x'] = round(min(0.92, max(0.08, base_x + phase['focus_dx'] + drift)), 4)
    life['focus_y'] = round(min(0.92, max(0.08, base_y + phase['focus_dy'] - drift * 0.5)), 4)
    life['zoom_from'] = round(phase['zoom_from'] + nudge, 4)
    life['zoom_to'] = round(phase['zoom_to'] + nudge, 4)
    life['transition'] = 'cut'
    for key in ('after_src', 'after_file', 'after_key', 'after_asset_id', 'change_at'):
        life.pop(key, None)
    if index > 0:
        life['is_stage_start'] = False
    child['life'] = life
    child['duration'] = duration
    return child


_AFTER_PLATE_KEYS = ('after_src', 'after_file', 'after_key', 'after_asset_id')
_SWITCH_KEYS = ('state_before', 'state_after', 'change_at', *_AFTER_PLATE_KEYS)
_VISIBLE_MOTIONS = {'push', 'punch', 'whip'}


def _normalize_plate_src(raw: str) -> str:
    text = str(raw or '').replace('\\', '/').strip()
    while text.startswith('./'):
        text = text[2:]
    if text.startswith('public/'):
        text = text[len('public/'):]
    return text


def _public_plate_src(raw: str) -> str:
    """Player path. ``prepare`` publishes plates as ``media/<name>``."""
    text = _normalize_plate_src(raw)
    if text.startswith('media/'):
        return text
    name = Path(text).name
    return f'media/{name}' if name else text


def _has_after_plate(life: dict) -> bool:
    return any(str(life.get(key) or '').strip() for key in _AFTER_PLATE_KEYS)


def _plate_or_text_switch(life: dict) -> bool:
    if _has_after_plate(life):
        return True
    before = str(life.get('state_before') or '').strip()
    after = str(life.get('state_after') or '').strip()
    return bool(before and after and before != after)


def _clamped_change_at(life: dict) -> float:
    """Same 0.08–0.92 window the player uses when it fires a state change."""
    raw = life.get('change_at')
    try:
        number = 0.45 if raw is None else float(raw)
    except (TypeError, ValueError):
        number = 0.45
    if number != number:
        number = 0.45
    return min(0.92, max(0.08, number))


def _strip_state_switch(life: dict) -> None:
    for key in _SWITCH_KEYS:
        life.pop(key, None)


def _freeze_after_copy(life: dict) -> None:
    """Hold the after label for the rest of a text card. The swap already happened."""
    after_label = str(life.get('state_after') or '').strip()
    name = str(life.get('text_layer') or '').strip()
    if after_label:
        if name and after_label not in name:
            life['text_layer'] = f'{name} · {after_label}'
        else:
            life['text_layer'] = after_label
    _strip_state_switch(life)


def _retarget_after_plate(shot: dict, life: dict) -> dict | None:
    """Point ``file`` / ``key`` / ``src`` at the after plate. None when it is text-only."""
    after_file = str(life.get('after_file') or '').strip()
    after_src = str(life.get('after_src') or '').strip()
    after_key = str(life.get('after_key') or '').strip()
    after_asset = str(life.get('after_asset_id') or '').strip()
    if not any((after_file, after_src, after_key, after_asset)):
        return None
    child = dict(shot)
    if after_file:
        child['file'] = after_file
        child['key'] = after_key or after_asset or Path(after_file).stem
        child.pop('src', None)
        return child
    public_src = _normalize_plate_src(after_src).startswith('media/') if after_src else False
    if after_src and not public_src and Path(after_src).is_file():
        child['file'] = after_src
        child['key'] = after_key or after_asset or Path(after_src).stem
        child.pop('src', None)
        return child
    if after_src:
        child.pop('file', None)
        child['src'] = _public_plate_src(after_src)
        child['key'] = after_key or after_asset or Path(after_src).stem
        return child
    child['key'] = after_key or after_asset
    return child


def _opening_visual_seconds(shot: dict, fps: int | None = None) -> float | None:
    """When this shot itself starts moving, or None when it is one locked-off look.

    Empty motion is a push in the player. ``hold``, ``cut``, and ``establishing``
    are not. A state or impact plate waits until ``change_at``.
    """
    if shot.get('pixel') or shot_is_animated(shot):
        return 0.0
    life = shot.get('life') if isinstance(shot.get('life'), dict) else {}
    motion = str(life.get('motion') or '')
    seconds = _shot_seconds(shot, fps)
    if motion in _VISIBLE_MOTIONS:
        return 0.0
    if not motion and str(life.get('shot_kind') or '') not in {'diagram', 'archive'}:
        return 0.0
    if motion == 'impact':
        if _plate_or_text_switch(life):
            return _clamped_change_at(life) * seconds
        return 0.0
    if motion == 'state':
        if _plate_or_text_switch(life):
            return _clamped_change_at(life) * seconds
        return 0.0
    return None


def _needs_opening_move(shot: dict, duration: float) -> bool:
    if duration <= VIRTUAL_OPENER_SECONDS + 1e-6:
        return False
    probe = dict(shot)
    probe['duration'] = duration
    seen = _opening_visual_seconds(probe)
    return seen is None or seen > VIRTUAL_OPENER_SECONDS + 1e-3


def _stamp_opening_move(shot: dict, duration: float) -> dict:
    """A 1–3s opener that cannot be cut still has to move inside the first second."""
    phase = _VIRTUAL_PHASES[1]
    child = dict(shot)
    life = dict(shot['life']) if isinstance(shot.get('life'), dict) else {}
    base_x = _focus_value(life.get('focus_x'), 0.50)
    base_y = _focus_value(life.get('focus_y'), 0.46)
    life['virtual_phase'] = phase['virtual_phase']
    life['virtual_camera'] = True
    life['motion'] = 'push'
    if not life.get('framing'):
        life['framing'] = phase['framing']
    life['focus_x'] = round(min(0.92, max(0.08, base_x + phase['focus_dx'])), 4)
    life['focus_y'] = round(min(0.92, max(0.08, base_y + phase['focus_dy'])), 4)
    life['zoom_from'] = round(phase['zoom_from'], 4)
    life['zoom_to'] = round(phase['zoom_to'], 4)
    if not life.get('transition'):
        life['transition'] = 'cut'
    child['life'] = life
    child['duration'] = duration
    return child


def _pull_state_change_forward(shot: dict, duration: float) -> dict:
    """Last resort when a state opener is too short to cut and switches after 1s."""
    life = dict(shot.get('life') or {})
    motion = str(life.get('motion') or '')
    if motion in {'state', 'impact'} and _plate_or_text_switch(life):
        limit = VIRTUAL_OPENER_SECONDS / max(duration, 0.25)
        life['change_at'] = round(min(_clamped_change_at(life), max(0.08, limit)), 4)
        child = dict(shot)
        child['life'] = life
        child['duration'] = duration
        return child
    return _stamp_opening_move(shot, duration)


def _compose_state_pieces(shot: dict, parts: list[float]) -> list[dict]:
    """First piece keeps the only before/after. Later pieces are the after look."""
    source = shot.get('life') if isinstance(shot.get('life'), dict) else {}
    head = dict(shot)
    head['life'] = dict(source)
    head['duration'] = parts[0]
    pieces = [head]
    text_only = not _has_after_plate(source)
    for phase, part in enumerate(parts[1:]):
        base = dict(shot) if text_only else (_retarget_after_plate(shot, source) or dict(shot))
        follow = dict(source)
        if text_only:
            _freeze_after_copy(follow)
        else:
            _strip_state_switch(follow)
        base['life'] = follow
        # Phase starts at 1 so the follow-up is not marked as the stage entrance.
        pieces.append(_with_virtual_phase(base, part, phase + 1))
    return pieces


def _expand_state_shot(shot: dict, duration: float, *, opener: bool) -> list[dict]:
    if duration > VIRTUAL_MAX_SECONDS + 1e-6:
        parts = _virtual_slices(duration, opener=opener)
    elif opener and _needs_opening_move(shot, duration):
        tail = duration - VIRTUAL_OPENER_SECONDS
        if tail >= 0.25:
            parts = [VIRTUAL_OPENER_SECONDS, tail]
        else:
            return [_pull_state_change_forward(shot, duration)]
    else:
        return [shot]
    if len(parts) < 2:
        return [shot]
    return _compose_state_pieces(shot, parts)


def expand_life_virtual_shots(shots: list[dict]) -> list[dict]:
    """Break long fast-life stills into virtual-camera looks.

    A before/after shot may be cut under 3s, but the swap runs on the first
    piece only. Later pieces show the after plate, or the after label when
    the change is a text card, and do not carry ``change_at``. A 1–3s opener
    that would otherwise sit locked-off gets a push instead of a hard cut.
    """
    expanded: list[dict] = []
    for index, shot in enumerate(shots):
        if not _still_life_shot(shot):
            expanded.append(shot)
            continue
        duration = max(.25, float(shot.get('duration', 4) or 4))
        opener = index == 0
        if _state_life_shot(shot):
            expanded.extend(_expand_state_shot(shot, duration, opener=opener))
            continue
        parts = _virtual_slices(duration, opener=opener)
        if len(parts) < 2:
            if opener and _needs_opening_move(shot, duration):
                expanded.append(_stamp_opening_move(shot, duration))
            else:
                expanded.append(shot)
            continue
        expanded.extend(_with_virtual_phase(shot, part, phase) for phase, part in enumerate(parts))
    return expanded


def life_fast_delivery(doc: dict, width: int, height: int) -> bool:
    """TikTok, the short cut, or a portrait frame. Those are the paced life films."""
    if doc.get('variant') != 'life':
        return False
    export = doc.get('fromart_export') if isinstance(doc.get('fromart_export'), dict) else {}
    platform = str(
        doc.get('platform') or doc.get('channel') or export.get('platform') or doc.get('format') or ''
    ).strip().lower()
    if platform in {'tiktok', 'tik_tok'}:
        return True
    cut = str(export.get('cut') or doc.get('cut') or '').strip().lower()
    if cut == 'short':
        return True
    orientation = str(export.get('orientation') or doc.get('orientation') or '').strip().lower()
    return orientation == 'portrait' or height > width


def life_cta_disabled(doc: dict) -> bool:
    """True when the manifest asks for a TikTok delivery with no end card."""
    if doc.get('no_cta') is True or doc.get('skip_cta') is True or doc.get('cta') is False:
        return True
    export = doc.get('fromart_export') if isinstance(doc.get('fromart_export'), dict) else {}
    marks = (
        doc.get('cta'), doc.get('cta_mode'), doc.get('promotion_preset'),
        export.get('cta'), export.get('promotion'), export.get('promotion_preset'),
    )
    if any(str(mark).strip().lower() in {'none', 'off', 'no', 'tiktok'} for mark in marks if mark not in (None, True)):
        return True
    card = doc.get('cta_card')
    if isinstance(card, dict) and (
        card.get('enabled') is False or str(card.get('mode') or '').strip().lower() in {'none', 'off'}
    ):
        return True
    return False


def life_cta_seconds(doc: dict, width: int = 1280, height: int = 720) -> float:
    """End-card length. Fast life films use 2.5s; an explicit no-CTA mark uses none.

    Landscape life manifests that predate the TikTok pacing keep the 8.5s card.
    Other variants stay at 3.8s.
    """
    if doc.get('variant') != 'life':
        return 3.8
    if life_cta_disabled(doc):
        return 0.0
    if life_fast_delivery(doc, width, height):
        return 2.5
    return 8.5


def inter_voice_gaps(tracks: list[dict]) -> list[float]:
    """Seconds of silence inserted between non-loop lines. Negative means overlap."""
    voices: list[tuple[float, float]] = []
    for track in tracks:
        if track.get('loop') or track.get('scene_number') is None:
            continue
        if track.get('start_ms') is None or track.get('_duration') is None:
            continue
        voices.append((float(track['start_ms']) / 1000.0, float(track['_duration'])))
    voices.sort()
    gaps: list[float] = []
    for (start, duration), (nxt, _) in zip(voices, voices[1:]):
        gaps.append(nxt - (start + duration))
    return gaps


def median_number(values: list[float]) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _shot_seconds(shot: dict, fps: int | None) -> float:
    duration = float(shot.get('duration') or 0)
    if fps:
        return duration / fps
    return duration


def virtual_camera_signature(shot: dict) -> tuple:
    life = shot.get('life') if isinstance(shot.get('life'), dict) else {}
    return (
        str(shot.get('src') or shot.get('file') or shot.get('key') or ''),
        str(life.get('motion') or ''),
        str(life.get('virtual_phase') or ''),
        str(life.get('framing') or ''),
        life.get('focus_x'),
        life.get('focus_y'),
        life.get('zoom_from'),
        life.get('zoom_to'),
    )


def first_visual_change_seconds(shots: list[dict], fps: int | None = None) -> float | None:
    """Seconds until a cut, a state swap, or an in-shot camera move.

    A push on the opening shot counts immediately. A timeline that never
    changes returns its full length, so a locked-off opener fails the
    one-second check.
    """
    if not shots:
        return None
    own = _opening_visual_seconds(shots[0], fps)
    signature = virtual_camera_signature(shots[0])
    elapsed = 0.0
    for shot in shots:
        if virtual_camera_signature(shot) != signature:
            if own is None:
                return elapsed
            return min(own, elapsed)
        elapsed += _shot_seconds(shot, fps)
    if own is None:
        return elapsed
    return min(own, elapsed)


def repeated_state_switches(shots: list[dict]) -> list[str]:
    """Tokens of a before/after change that appears on more than one shot."""
    seen: dict[str, int] = {}
    for shot in shots:
        life = shot.get('life') if isinstance(shot.get('life'), dict) else None
        if not life:
            continue
        after = life.get('after_src') or life.get('after_file') or life.get('after_key')
        before = str(life.get('state_before') or '').strip()
        after_name = str(life.get('state_after') or '').strip()
        state_motion = str(life.get('motion') or '') == 'state'
        text_switch = bool(before and after_name and before != after_name)
        if not state_motion and not after and not text_switch:
            continue
        if text_switch and not state_motion and not after:
            token = f'text:{before}->{after_name}'
        else:
            token = f'plate:{after or ""}:{before}->{after_name}'
        seen[token] = seen.get(token, 0) + 1
    return [token for token, count in seen.items() if count > 1]


def life_tiktok_pacing_issues(
    shots: list[dict],
    tracks: list[dict] | None = None,
    *,
    fps: int | None = None,
    cta_seconds: float | None = None,
    cta_expected: float | None = None,
) -> list[str]:
    """Checks for a controllable life TikTok timeline. Empty means it passes."""
    issues: list[str] = []
    if tracks is not None:
        for gap in inter_voice_gaps(tracks):
            if gap > MAX_SYNTHESIZED_SILENCE + 1e-3:
                issues.append(f'synthesized silence {gap:.3f}s')
    if shots:
        lengths = [_shot_seconds(shot, fps) for shot in shots]
        for index, length in enumerate(lengths, start=1):
            if length > VIRTUAL_MAX_SECONDS + 1e-3:
                issues.append(f'shot {index} {length:.3f}s')
        mid = median_number(lengths)
        if mid > VIRTUAL_MAX_SECONDS + 1e-3:
            issues.append(f'median shot {mid:.3f}s')
        change = first_visual_change_seconds(shots, fps)
        if change is not None and change > VIRTUAL_OPENER_SECONDS + 1e-3:
            issues.append(f'first visual change {change:.3f}s')
        dupes = repeated_state_switches(shots)
        if dupes:
            issues.append(f'repeated state switch {", ".join(dupes)}')
    if cta_expected is not None and cta_seconds is not None and abs(cta_seconds - cta_expected) > 1e-6:
        issues.append(f'cta {cta_seconds}s expected {cta_expected}s')
    return issues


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
