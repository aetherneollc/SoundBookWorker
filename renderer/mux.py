#!/usr/bin/env python3
"""Mix a silent Godot movie with the ``stage.json`` audio bed into an H.264 MP4.

    python renderer/mux.py take.avi stage.json output.mp4
    python renderer/mux.py take.avi stage.json output.mp4 --loudnorm

The picture is re-encoded (``libx264``, medium, CRF 20, yuv420p, faststart) and
the sound is AAC at 48 kHz. Output length follows the video frame count. A
stage with no audio tracks still produces a playable MP4 with a silent bed.

``--loudnorm`` (and ``mux(..., cinematic_mix=True)``) keeps that contract and
adds a six-bus post mix: dialogue clarity, music ducking, a room-tone bed,
EBU R128 loudnorm at -14 LUFS / -1 dBTP / LRA 11, and an optional scene grade.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path


VIDEO_ENCODE = [
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2',
    '-movflags', '+faststart',
]
# Single-pass target. Two-pass measured_ values are appended after this prefix.
LOUDNORM_FILTER = 'loudnorm=I=-14:TP=-1:LRA=11'
LOUDNESS_TARGET_LUFS = -14.0
TRUE_PEAK_DBTP = -1.0
LOUDNESS_RANGE_LU = 11.0
CINEMATIC_BUSES = ('dialogue', 'foley', 'ambience', 'sfx', 'music', 'room_tone')
SIDECHAIN_FILTER = 'sidechaincompress=threshold=0.03:ratio=8:attack=80:release=300:makeup=1'
_BUS_PROCESS = {
    'dialogue': (
        'highpass=f=90,equalizer=f=220:t=q:w=1:g=-2.5,equalizer=f=3400:t=q:w=1.1:g=3,'
        'acompressor=threshold=0.1:ratio=3:attack=8:release=90:makeup=1.4'
    ),
    'foley': 'highpass=f=40',
    'ambience': 'highpass=f=30,lowpass=f=8000,volume=0.900',
    'sfx': 'highpass=f=50',
    'music': 'highpass=f=30,equalizer=f=3200:t=q:w=1:g=-1.5',
    'room_tone': 'highpass=f=50,lowpass=f=1600,volume=0.850',
}
_USAGE = 'usage: python renderer/mux.py <video.avi> <stage.json> <output.mp4>'


class MixPlan:
    """ffmpeg inputs (the video is already input 0) and the audio filter graph."""

    def __init__(self, input_args: list[str], filter_complex: str, duration: float, video_filters: str = ''):
        self.input_args = input_args
        self.filter_complex = filter_complex
        self.duration = duration
        self.video_filters = video_filters or ''


def ffmpeg_executable() -> str:
    """Prefer a ``ffmpeg`` on ``PATH``, then the binary shipped with imageio-ffmpeg."""
    found = shutil.which('ffmpeg')
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise RuntimeError('ffmpeg not found on PATH and imageio-ffmpeg is not installed') from exc
    binary = imageio_ffmpeg.get_ffmpeg_exe()
    if not binary:
        raise RuntimeError('imageio-ffmpeg did not provide an ffmpeg binary')
    return binary


def _format_seconds(value: float) -> str:
    return f'{max(0.0, value):.6f}'


def _clock_to_seconds(hours: str, minutes: str, seconds: str) -> float:
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def probe_loop_samples(path: Path, ffmpeg: str) -> int:
    """Sample frames in one channel, which is what ``aloop``'s ``size`` counts."""
    if path.suffix.lower() == '.wav':
        try:
            with wave.open(str(path), 'rb') as handle:
                return max(1, handle.getnframes())
        except wave.Error:
            pass
    proc = subprocess.run(
        [ffmpeg, '-hide_banner', '-nostdin', '-i', str(path)],
        text=True, encoding='utf-8', errors='replace',
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    rate = re.search(r'(\d+)\s+Hz', proc.stderr)
    duration = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', proc.stderr)
    if rate and duration:
        seconds = _clock_to_seconds(*duration.groups())
        return max(1, int(round(seconds * int(rate.group(1)))))
    return 48000


def probe_video_duration(ffmpeg: str, path: Path, fallback_seconds: float = 0.0) -> float:
    """Duration snapped to the video frame count, so the MP4 matches the movie."""
    proc = subprocess.run(
        [ffmpeg, '-hide_banner', '-nostdin', '-i', str(path)],
        text=True, encoding='utf-8', errors='replace',
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    text = proc.stderr or ''
    duration_match = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', text)
    fps_match = re.search(r'(\d+(?:\.\d+)?)\s+fps', text)
    if duration_match and fps_match:
        seconds = _clock_to_seconds(*duration_match.groups())
        fps = float(fps_match.group(1))
        if seconds > 0 and fps > 0:
            frames = max(1, round(seconds * fps))
            return frames / fps
    if duration_match:
        seconds = _clock_to_seconds(*duration_match.groups())
        if seconds > 0:
            return seconds
    if fallback_seconds > 0:
        return fallback_seconds
    tail = text[-800:]
    raise RuntimeError(f'Unable to read video duration from {path.name}: {tail}')


def _track_chain(index: int, track: dict, duration: float, label: str, extra: str = '') -> str:
    delay_ms = max(0, int(track.get('start_ms') or 0))
    volume = max(0.0, min(4.0, float(track.get('volume', 1.0))))
    remain = max(0.001, duration - delay_ms / 1000.0)
    # aloop's size is in source samples, so it has to run before the 48 kHz resample.
    if track.get('loop'):
        samples = max(1, int(track.get('loop_samples') or 48000))
        steps = [f'[{index}:a]aloop=loop=-1:size={samples}']
    else:
        steps = [f'[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo']
    if track.get('loop'):
        steps.append('aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo')
    steps.append(f'atrim=0:{_format_seconds(remain)}')
    steps.append('asetpts=PTS-STARTPTS')
    steps.append(f'apad=whole_dur={_format_seconds(remain)}')
    if delay_ms:
        steps.append(f'adelay={delay_ms}:all=1')
    if extra:
        steps.append(extra)
    steps.append(f'volume={volume:.3f}')
    return ','.join(steps) + f'[{label}]'


def _finish(chain_labels: list[str], duration: float) -> str:
    duration_text = _format_seconds(duration)
    tail = (
        f'alimiter=limit=0.95,atrim=0:{duration_text},'
        f'apad=whole_dur={duration_text},aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[aout]'
    )
    if len(chain_labels) == 1:
        # The single chain was already labelled; rename by running it through anull-free trim.
        return f'{chain_labels[0]}{tail}'
    mix = (
        f"{''.join(chain_labels)}amix=inputs={len(chain_labels)}:"
        f'duration=longest:dropout_transition=0:normalize=0,{tail}'
    )
    return mix


def build_mix_plan(tracks: list[dict], duration: float) -> MixPlan:
    """Build the audio graph for ``tracks`` over exactly ``duration`` seconds.

    ``tracks`` items use ``file``, ``start_ms``, ``volume``, and ``loop``.
    A looping track may also carry ``loop_samples`` (one channel of the bed).
    An empty list yields a silent stereo bed, not an error.
    """
    if duration <= 0:
        raise ValueError('video duration must be positive')
    duration_text = _format_seconds(duration)
    if not tracks:
        return MixPlan(
            ['-f', 'lavfi', '-t', duration_text, '-i', 'anullsrc=r=48000:cl=stereo'],
            f'[1:a]atrim=0:{duration_text},asetpts=PTS-STARTPTS[aout]',
            duration,
        )
    input_args: list[str] = []
    chains: list[str] = []
    labels: list[str] = []
    for offset, track in enumerate(tracks, start=1):
        file_name = str(track.get('file') or track.get('src') or '')
        if not file_name:
            raise ValueError('audio track is missing a file')
        input_args.extend(['-i', file_name])
        label = 'aout' if len(tracks) == 1 else f'a{offset}'
        # Single-track graphs finish in one chain so the label is already [aout].
        if len(tracks) == 1:
            body = _track_chain(offset, track, duration, 'src')
            chains.append(body)
            labels.append('[src]')
        else:
            chains.append(_track_chain(offset, track, duration, label))
            labels.append(f'[{label}]')
    if len(tracks) == 1:
        filter_complex = chains[0] + ';' + _finish(labels, duration)
    else:
        filter_complex = ';'.join(chains + [_finish(labels, duration)])
    return MixPlan(input_args, filter_complex, duration)


def build_ffmpeg_command(ffmpeg: str, video: Path, plan: MixPlan, output: Path) -> list[str]:
    command = [
        ffmpeg, '-y', '-nostdin', '-i', str(video),
        *plan.input_args,
        '-filter_complex', plan.filter_complex,
        '-map', '0:v:0', '-map', '[aout]',
    ]
    video_filters = getattr(plan, 'video_filters', '') or ''
    if video_filters:
        command.extend(['-vf', video_filters])
    command.extend([
        *VIDEO_ENCODE,
        '-t', _format_seconds(plan.duration),
        str(output),
    ])
    return command


def _resolve_audio(track: dict, stage_path: Path) -> Path | None:
    raw = track.get('file') or track.get('src')
    if not isinstance(raw, str) or not raw.strip():
        return None
    path = Path(raw)
    if path.is_file():
        return path
    beside = stage_path.parent / path
    if beside.is_file():
        return beside
    return path


def _stage_fallback_seconds(stage: dict) -> float:
    fps = float(stage.get('fps') or 0)
    frames = float(stage.get('total_frames') or 0)
    if fps > 0 and frames > 0:
        return frames / fps
    return 0.0


def _run(command: list[str]) -> None:
    proc = subprocess.run(
        command, text=True, encoding='utf-8', errors='replace',
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '')[-4000:]
        raise RuntimeError(f'ffmpeg exited {proc.returncode}:\n{detail}')


def _fmt_filter_number(value: float) -> str:
    return f'{round(float(value), 4):.4f}'.rstrip('0').rstrip('.')


def _exposure_to_ev(value: float) -> float:
    """Lighting-preset exposure is a tonemap multiplier. Stops pass through outside that band."""
    number = float(value)
    if 0.25 <= number <= 2.5:
        return math.log2(max(number, 1e-6))
    return number


def _temperature_to_kelvin(value: float) -> int:
    number = float(value)
    kelvin = number if abs(number) > 3.0 else 6500.0 + number * 2200.0
    return int(round(max(2500.0, min(11000.0, kelvin))))


def _ffmpeg_filter_path(path: Path) -> str:
    text = Path(path).as_posix().replace("'", r"\'").replace(':', '\\:')
    return f"'{text}'"


def _coerce_grade(grade: dict | str | Path | None) -> dict | None:
    if grade is None:
        return None
    if isinstance(grade, (str, Path)):
        loaded = json.loads(Path(grade).read_text(encoding='utf-8'))
        if not isinstance(loaded, dict):
            raise ValueError('grade file must contain a JSON object')
        grade = loaded
    if not isinstance(grade, dict):
        raise ValueError('grade must be an object')
    nested = grade.get('grade')
    if isinstance(nested, dict):
        flat = dict(nested)
        tonemap = grade.get('tonemap') if isinstance(grade.get('tonemap'), dict) else {}
        if 'exposure' not in flat and tonemap.get('exposure') is not None:
            flat['exposure'] = tonemap['exposure']
        for key in ('lut', 'cube'):
            if grade.get(key) and key not in flat:
                flat[key] = grade[key]
        return flat
    return dict(grade)


def build_color_grade_filter(grade: dict | None, *, require_lut_file: bool = False) -> str:
    """Scene grade: exposure, contrast, temperature, saturation, optional cube, vignette."""
    if not isinstance(grade, dict) or not grade:
        return ''
    parts: list[str] = []
    if grade.get('exposure_ev') is not None:
        ev = float(grade['exposure_ev'])
    elif grade.get('exposure') is not None:
        ev = _exposure_to_ev(float(grade['exposure']))
    else:
        ev = None
    if ev is not None:
        parts.append(f'exposure=exposure={_fmt_filter_number(ev)}')
    eq_bits: list[str] = []
    if grade.get('contrast') is not None:
        eq_bits.append(f'contrast={_fmt_filter_number(float(grade["contrast"]))}')
    if grade.get('saturation') is not None:
        eq_bits.append(f'saturation={_fmt_filter_number(float(grade["saturation"]))}')
    if eq_bits:
        parts.append('eq=' + ':'.join(eq_bits))
    if grade.get('temperature') is not None:
        parts.append(f'colortemperature=temperature={_temperature_to_kelvin(float(grade["temperature"]))}')
    lut = grade.get('lut') or grade.get('cube')
    if lut and (not require_lut_file or Path(lut).is_file()):
        parts.append(f'lut3d=file={_ffmpeg_filter_path(Path(lut))}')
    vignette = grade.get('vignette')
    if vignette is not None and float(vignette) > 0.01:
        strength = max(0.0, min(1.0, float(vignette)))
        angle = math.pi * (0.5 - 0.375 * strength)
        parts.append(f'vignette=angle={_fmt_filter_number(angle)}:mode=forward')
    return ','.join(parts)


def infer_audio_bus(track: dict) -> str:
    bus = str(track.get('bus') or '').strip().lower()
    if bus in CINEMATIC_BUSES:
        return bus
    kind = str(track.get('kind') or '').strip().lower()
    name = Path(str(track.get('file') or '')).name.lower()
    if kind in {'dialogue', 'voice', 'speech', 'line'} or 'dialog' in name or name.startswith('voice'):
        return 'dialogue'
    if kind in {'tension', 'conflict', 'action', 'climax', 'release'} or kind.startswith('music') or 'music' in name:
        return 'music'
    if kind in {'room_tone', 'roomtone'}:
        return 'room_tone'
    if kind in {'ambience', 'ambient', 'engine'}:
        return 'ambience'
    if kind.startswith('footstep') or kind in {'cloth_rustle', 'foley', 'module_detach', 'module_install'}:
        return 'foley'
    return 'sfx'


def build_cinematic_mix_plan(
    tracks: list[dict],
    duration: float,
    grade: dict | str | Path | None = None,
    *,
    require_lut_file: bool = False,
) -> MixPlan:
    """Six-bus post mix ending in ``loudnorm=I=-14:TP=-1:LRA=11``."""
    if duration <= 0:
        raise ValueError('video duration must be positive')
    duration_text = _format_seconds(duration)
    grouped: dict[str, list[dict]] = {bus: [] for bus in CINEMATIC_BUSES}
    for track in tracks:
        grouped[infer_audio_bus(track)].append(track)
    input_args: list[str] = []
    chains: list[str] = []
    bus_labels: dict[str, str] = {}
    index = 1

    def consume(track: dict) -> str:
        nonlocal index
        file_name = str(track.get('file') or track.get('src') or '')
        if not file_name:
            raise ValueError('audio track is missing a file')
        input_args.extend(['-i', file_name])
        label = f's{index}'
        chains.append(_track_chain(index, track, duration, label, str(track.get('fx') or '')))
        index += 1
        return label

    for bus in CINEMATIC_BUSES:
        items = grouped[bus]
        if bus == 'room_tone' and not items:
            input_args.extend([
                '-f', 'lavfi', '-t', duration_text, '-i', 'anoisesrc=r=48000:a=0.05:c=brown',
            ])
            label = f's{index}'
            chains.append(
                f'[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,'
                f'highpass=f=50,lowpass=f=1600,atrim=0:{duration_text},asetpts=PTS-STARTPTS,'
                f'apad=whole_dur={duration_text},volume=0.160[{label}]'
            )
            index += 1
            bus_labels[bus] = label
            continue
        if not items:
            continue
        labels = [consume(track) for track in items]
        if len(labels) == 1:
            mixed = labels[0]
        else:
            mixed = f'{bus[:2]}M'
            joined = ''.join(f'[{name}]' for name in labels)
            chains.append(
                f'{joined}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0[{mixed}]'
            )
        processed = f'{bus[:2]}P'
        chains.append(f'[{mixed}]{_BUS_PROCESS[bus]}[{processed}]')
        bus_labels[bus] = processed

    if 'dialogue' in bus_labels and 'music' in bus_labels:
        dialogue_label = bus_labels['dialogue']
        music_label = bus_labels['music']
        chains.append(f'[{dialogue_label}]asplit=2[dlgMix][dlgKey]')
        chains.append(f'[{music_label}][dlgKey]{SIDECHAIN_FILTER}[musDuck]')
        bus_labels['dialogue'] = 'dlgMix'
        bus_labels['music'] = 'musDuck'

    order = [bus for bus in CINEMATIC_BUSES if bus in bus_labels]
    tail = (
        f'alimiter=limit=0.89,{LOUDNORM_FILTER},atrim=0:{duration_text},'
        f'apad=whole_dur={duration_text},aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[aout]'
    )
    if len(order) == 1:
        chains.append(f'[{bus_labels[order[0]]}]{tail}')
    else:
        joined = ''.join(f'[{bus_labels[bus]}]' for bus in order)
        chains.append(
            f'{joined}amix=inputs={len(order)}:duration=longest:dropout_transition=0:normalize=0,{tail}'
        )
    flat = _coerce_grade(grade)
    video_filters = build_color_grade_filter(flat, require_lut_file=require_lut_file) if flat else ''
    return MixPlan(input_args, ';'.join(chains), duration, video_filters)


def _parse_loudnorm_stats(text: str) -> dict | None:
    match = re.search(
        r'\{\s*"input_i"\s*:\s*".*?"\s*,.*?"target_offset"\s*:\s*".*?"\s*\}',
        text,
        re.DOTALL,
    )
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    required = ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset')
    if any(key not in data for key in required):
        return None
    try:
        if not all(math.isfinite(float(data[key])) for key in required):
            return None
    except (TypeError, ValueError):
        return None
    return data


def _measure_loudnorm(ffmpeg: str, video: Path, plan: MixPlan) -> dict | None:
    if LOUDNORM_FILTER not in plan.filter_complex:
        return None
    graph = plan.filter_complex.replace(LOUDNORM_FILTER, LOUDNORM_FILTER + ':print_format=json', 1)
    command = [
        ffmpeg, '-hide_banner', '-nostdin', '-i', str(video),
        *plan.input_args,
        '-filter_complex', graph,
        '-map', '[aout]',
        '-f', 'null', '-',
    ]
    proc = subprocess.run(
        command, text=True, encoding='utf-8', errors='replace',
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if proc.returncode != 0:
        return None
    return _parse_loudnorm_stats(proc.stderr or '')


def _plan_with_measured_loudnorm(plan: MixPlan, stats: dict) -> MixPlan:
    measured = (
        f'{LOUDNORM_FILTER}:measured_I={stats["input_i"]}:measured_LRA={stats["input_lra"]}:'
        f'measured_TP={stats["input_tp"]}:measured_thresh={stats["input_thresh"]}:'
        f'offset={stats["target_offset"]}:linear=true'
    )
    graph = plan.filter_complex.replace(LOUDNORM_FILTER, measured, 1)
    return MixPlan(list(plan.input_args), graph, plan.duration, plan.video_filters)


def mux(
    video: Path,
    stage_json: Path,
    output: Path,
    ffmpeg: str | None = None,
    *,
    cinematic_mix: bool = False,
    loudnorm: bool = False,
    grade: dict | str | Path | None = None,
    two_pass: bool = True,
) -> None:
    """Encode ``video`` plus the stage audio bed to ``output``.

    Positional arguments match the original 3-arg / optional-ffmpeg callers.
    ``cinematic_mix`` or ``loudnorm`` selects the -14 LUFS post mix.
    """
    video = Path(video)
    stage_json = Path(stage_json)
    output = Path(output)
    if not video.is_file():
        raise FileNotFoundError(video)
    stage = json.loads(stage_json.read_text(encoding='utf-8'))
    if not isinstance(stage, dict):
        raise ValueError('stage.json root must be an object')
    binary = ffmpeg or ffmpeg_executable()
    stage_seconds = _stage_fallback_seconds(stage)
    duration = probe_video_duration(binary, video, stage_seconds)
    # --quit-after keeps writing after the timeline. Those extra frames are
    # duplicates of the last picture and must not be published. A stall inside
    # the timeline is not trimmed here; freeze QC rejects that movie.
    if stage_seconds > 0 and duration > stage_seconds + 0.05:
        duration = stage_seconds
    prepared: list[dict] = []
    for track in stage.get('audio') or []:
        if not isinstance(track, dict):
            continue
        path = _resolve_audio(track, stage_json)
        if path is None:
            continue
        if not path.is_file():
            raise FileNotFoundError(path)
        item = {
            'file': str(path),
            'start_ms': max(0, int(float(track.get('start_ms') or 0))),
            'volume': max(0.0, min(4.0, float(track.get('volume', 1.0)))),
            'loop': bool(track.get('loop')),
        }
        for key in ('bus', 'kind', 'fx'):
            if track.get(key):
                item[key] = track[key]
        if track.get('duration_s'):
            item['duration_s'] = float(track['duration_s'])
        if item['loop']:
            item['loop_samples'] = probe_loop_samples(path, binary)
        prepared.append(item)
    use_cinematic = bool(cinematic_mix or loudnorm)
    if use_cinematic:
        plan = build_cinematic_mix_plan(prepared, duration, grade, require_lut_file=True)
    else:
        plan = build_mix_plan(prepared, duration)
    output.parent.mkdir(parents=True, exist_ok=True)
    encoded = False
    if use_cinematic and two_pass:
        measured = _measure_loudnorm(binary, video, plan)
        if measured is not None:
            try:
                _run(build_ffmpeg_command(binary, video, _plan_with_measured_loudnorm(plan, measured), output))
                encoded = True
            except RuntimeError:
                encoded = False
    if not encoded:
        _run(build_ffmpeg_command(binary, video, plan, output))
    print(
        f'Muxed {output.name}: {len(prepared)} audio tracks, {duration:.3f}s',
        flush=True,
    )


def parse_mux_args(args: list[str]) -> dict[str, str | bool | None]:
    """Split the historical 3-position CLI from optional ``--loudnorm`` / ``--grade``."""
    loudnorm = False
    grade: str | None = None
    positional: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token in ('--loudnorm', '--cinematic'):
            loudnorm = True
        elif token == '--grade':
            index += 1
            if index >= len(args):
                raise SystemExit(_USAGE)
            grade = args[index]
        elif token.startswith('-'):
            raise SystemExit(_USAGE)
        else:
            positional.append(token)
        index += 1
    if len(positional) != 3:
        raise SystemExit(_USAGE)
    return {
        'video': positional[0],
        'stage': positional[1],
        'output': positional[2],
        'loudnorm': loudnorm,
        'grade': grade,
    }


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    parsed = parse_mux_args(args)
    mux(
        Path(str(parsed['video'])),
        Path(str(parsed['stage'])),
        Path(str(parsed['output'])),
        cinematic_mix=bool(parsed['loudnorm']),
        loudnorm=bool(parsed['loudnorm']),
        grade=str(parsed['grade']) if parsed['grade'] else None,
    )


if __name__ == '__main__':
    main()
