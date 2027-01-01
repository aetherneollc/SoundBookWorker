"""Conform, color grade, subtle bloom/grain, subtitles, sidechain ducking, and contact sheet."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .schema import Shot, ShotPlan
from .state import StateStore
from .voice import display_text


def find_cjk_font() -> str | None:
    candidates = (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        str(Path.home() / ".local/share/fonts/NotoSansCJKsc-Regular.otf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def _escape_filter_path(p: str) -> str:
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_clip_vf(
    shot: Shot,
    *,
    width: int,
    height: int,
    fps: int = 24,
    is_film: bool = False,
) -> str:
    """Build the ffmpeg video filter chain for one normalized shot."""
    parts = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
    ]
    if shot.cadence == "twos" and "static" in (shot.camera_move or "").lower():
        parts.append(f"fps=12,fps={fps}")
    else:
        parts.append(f"fps={fps}")
    parts.append("format=yuv420p")
    # Restrained theatrical anime film grade: subtle contrast curve, neutral color, light vignette/grain.
    parts.append("curves=m='0/0.01 0.25/0.245 0.75/0.765 1/0.99'")
    parts.append("vignette=angle=PI/7:eval=init")
    parts.append("noise=alls=2:allf=t")
    # Unify SAR/range/matrix so concat + subsequent xfade never hit mid-stream format changes.
    parts.append("setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709")
    if is_film and width > height:
        # 2.39:1 scope letterbox bars on 16:9 canvas.
        active_h = int(round(width / 2.39))
        bar = max(0, (height - active_h) // 2)
        if bar > 0:
            parts.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill")
            parts.append(f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    return ",".join(parts)


def build_bloom_filtergraph(width: int, height: int) -> str:
    """Soft highlight bloom blended at low opacity via screen mode."""
    return (
        f"[0:v]split=2[base][glow_src];"
        f"[glow_src]curves=all='0/0 0.65/0 1/1',gblur=sigma=14[glow];"
        f"[base][glow]blend=all_mode=screen:all_opacity=0.10,format=yuv420p[vout]"
    )


def build_audio_duck_filtergraph(
    *,
    has_voice: bool,
    has_music: bool,
    has_ambience: bool,
    total_duration: float,
) -> tuple[str, str]:
    """Return (filter_complex_body, final_map_label) for voice + ducked music + ducked ambience."""
    # Inputs are arranged by caller: [0]=voice, [1]=music, [2]=ambience (subset depending on flags).
    idx = 0
    chains: list[str] = []
    if has_voice:
        chains.append(f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo[voice]")
        idx += 1
    if has_music:
        chains.append(f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.55[music_pre]")
        idx += 1
    if has_ambience:
        chains.append(f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.85[amb_pre]")
        idx += 1

    mix_inputs: list[str] = []
    if has_voice:
        sc_labels: list[str] = []
        if has_music:
            sc_labels.append("[voice_sc_m]")
        if has_ambience:
            sc_labels.append("[voice_sc_a]")
        if sc_labels:
            split_targets = "".join(sc_labels) + "[voice_mix]"
            chains.append(f"[voice]asplit={len(sc_labels) + 1}{split_targets}")
            mix_inputs.append("[voice_mix]")
        else:
            mix_inputs.append("[voice]")
        if has_music:
            chains.append(
                "[music_pre][voice_sc_m]sidechaincompress=threshold=0.04:ratio=6:attack=40:release=350[music_duck]"
            )
            mix_inputs.append("[music_duck]")
        if has_ambience:
            chains.append(
                "[amb_pre][voice_sc_a]sidechaincompress=threshold=0.05:ratio=4:attack=30:release=400[amb_duck]"
            )
            mix_inputs.append("[amb_duck]")
    else:
        if has_music:
            mix_inputs.append("[music_pre]")
        if has_ambience:
            mix_inputs.append("[amb_pre]")

    if not mix_inputs:
        chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{max(0.5, total_duration):.3f}[aout]")
        return ";".join(chains), "[aout]"
    if len(mix_inputs) == 1:
        chains.append(f"{mix_inputs[0]}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    else:
        chains.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,"
            "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]"
        )
    return ";".join(chains), "[aout]"


def _srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    return f"{ms // 3_600_000:02d}:{(ms // 60_000) % 60:02d}:{(ms // 1000) % 60:02d},{ms % 1000:03d}"


def _ass_ts(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    return f"{cs // 360_000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def write_subtitles(
    cues: list[tuple[Any, ...]],
    srt_path: Path,
    ass_path: Path,
    *,
    width: int,
    height: int,
) -> None:
    srt_lines = []
    for idx, row in enumerate(cues, 1):
        st, en, _spk, txt = row[0], row[1], row[2], row[3]
        plain = display_text(str(txt))
        srt_lines.append(f"{idx}\n{_srt_ts(st)} --> {_srt_ts(en)}\n{plain}\n")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    font_size = 44 if width >= height else 40
    margin_v = 56 if width >= height else 160
    ass = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Microsoft YaHei,{font_size},&H00FFFFFF,&H000000FF,&H00181820,&H64000000,"
        f"0,0,0,0,100,100,1,0,1,2.2,1.2,2,60,60,{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for row in cues:
        st, en, spk, txt = row[0], row[1], row[2], row[3]
        vo = bool(row[4]) if len(row) >= 5 else False
        clean = display_text(str(txt)).replace("\n", "\\N")
        styled_txt = f"{{\\i1}}{clean}" if vo else clean
        ass.append(f"Dialogue: 0,{_ass_ts(st)},{_ass_ts(en)},Default,{spk},0,0,0,,{styled_txt}")
    ass_path.write_text("\n".join(ass) + "\n", encoding="utf-8")


def _run_ffmpeg(cmd: list[str], *, timeout_s: float = 900.0) -> None:
    last_exc: subprocess.TimeoutExpired | None = None
    for attempt in range(2):
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            last_exc = exc
            if attempt == 0:
                print(
                    f"[conform] ffmpeg timed out after {timeout_s:.0f}s (attempt 1/2), retrying once: {cmd[-1] if cmd else ''}",
                    flush=True,
                )
                continue
            break
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {(proc.stderr or '')[-2500:]}")
        return
    raise RuntimeError(
        f"ffmpeg timed out after {timeout_s:.0f}s (2 attempts): {cmd[-1] if cmd else ''}"
    ) from last_exc


def _probe_media_duration(ffmpeg: str, path: Path) -> float | None:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not m:
        return None
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def _concat_with_transitions(
    ffmpeg: str,
    clips: list[tuple[Path, Shot]],
    out_path: Path,
    work_dir: Path,
) -> float:
    """Join clips honoring cut/dissolve(xfade) transitions; returns final duration."""
    if len(clips) == 1:
        _run_ffmpeg([ffmpeg, "-y", "-nostdin", "-i", str(clips[0][0]), "-c", "copy", str(out_path)])
        return clips[0][1].duration_s

    has_dissolve = any(s.transition_in == "dissolve" for _, s in clips[1:])
    if not has_dissolve:
        list_file = work_dir / "concat.txt"
        lines = [f"file '{p.resolve().as_posix().replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p, _ in clips]
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        _run_ffmpeg([ffmpeg, "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_path)])
        final_actual = _probe_media_duration(ffmpeg, out_path)
        return final_actual if final_actual else sum(s.duration_s for _, s in clips)

    # Sequential pairwise xfade / hard concat to keep filter graphs small and reliable.
    cur_path = clips[0][0]
    cur_dur = clips[0][1].duration_s
    for idx in range(1, len(clips)):
        nxt_path, nxt_shot = clips[idx]
        step_out = work_dir / f"join_{idx:04d}.mp4"
        if nxt_shot.transition_in == "dissolve":
            # Use the real (frame-quantized) duration of the accumulated file; if xfade offset + fade
            # exceeds the first input length, ffmpeg silently drops the second clip.
            actual = _probe_media_duration(ffmpeg, cur_path)
            if actual is not None and actual > 0.1:
                if abs(actual - cur_dur) > 0.04:
                    print(
                        f"[conform] xfade base duration corrected {cur_dur:.3f}s -> {actual:.3f}s before {nxt_shot.id}",
                        flush=True,
                    )
                cur_dur = actual
            fade_d = min(0.6, cur_dur * 0.25, nxt_shot.duration_s * 0.25)
            offset = max(0.05, cur_dur - fade_d - 0.05)
            _run_ffmpeg([
                ffmpeg, "-y", "-nostdin", "-i", str(cur_path), "-i", str(nxt_path),
                "-filter_complex", f"[0:v][1:v]xfade=transition=fade:duration={fade_d:.3f}:offset={offset:.3f},format=yuv420p[v]",
                "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-pix_fmt", "yuv420p", str(step_out),
            ])
            cur_dur = offset + nxt_shot.duration_s
        else:
            list_file = work_dir / f"pair_{idx:04d}.txt"
            list_file.write_text(
                f"file '{cur_path.resolve().as_posix()}'\nfile '{nxt_path.resolve().as_posix()}'\n",
                encoding="utf-8",
            )
            _run_ffmpeg([ffmpeg, "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(step_out)])
            cur_dur += nxt_shot.duration_s
        cur_path = step_out
    out_path.write_bytes(cur_path.read_bytes())
    final_actual = _probe_media_duration(ffmpeg, out_path)
    return final_actual if final_actual else cur_dur


def _build_contact_sheet(
    ffmpeg: str,
    shot_clips: list[tuple[Path, Shot]],
    out_path: Path,
    work_dir: Path,
) -> list[Path]:
    thumbs: list[Path] = []
    for idx, (clip, shot) in enumerate(shot_clips):
        mid = max(0.1, shot.duration_s * 0.5)
        frame = work_dir / f"thumb_{idx:03d}.jpg"
        proc = subprocess.run(
            [ffmpeg, "-y", "-nostdin", "-ss", f"{mid:.2f}", "-i", str(clip), "-frames:v", "1", "-q:v", "3", str(frame)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode == 0 and frame.is_file():
            thumbs.append(frame)
    if not thumbs:
        return []
    cols = 4
    rows = max(1, math.ceil(len(thumbs) / cols))
    tw, th = 480, 270
    sheet = Image.new("RGB", (cols * tw, rows * th), (18, 18, 22))
    draw = ImageDraw.Draw(sheet)
    for idx, fp in enumerate(thumbs):
        r, c = divmod(idx, cols)
        with Image.open(fp) as im:
            im = im.convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)
            sheet.paste(im, (c * tw, r * th))
        label = shot_clips[idx][1].id
        draw.rectangle([c * tw + 6, r * th + 6, c * tw + 110, r * th + 28], fill=(0, 0, 0))
        draw.text((c * tw + 12, r * th + 10), label, fill=(255, 255, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=92)
    return thumbs


def compute_shot_starts(shots: list[Shot]) -> tuple[list[float], float]:
    """Compute exact timeline start times and total duration honoring dissolve (xfade) overlaps."""
    starts: list[float] = []
    cur_dur = 0.0
    for idx, s in enumerate(shots):
        d = float(s.duration_s)
        if idx == 0:
            start = 0.0
            cur_dur = d
        elif s.transition_in == "dissolve":
            fade_d = min(0.6, cur_dur * 0.25, d * 0.25)
            start = max(0.05, cur_dur - fade_d)
            cur_dur = start + d
        else:
            start = cur_dur
            cur_dur += d
        starts.append(round(start, 4))
    return starts, round(cur_dur, 4)


def resolve_voice_overlaps(entries: list[dict[str, Any]], *, min_gap_s: float = 0.12) -> list[dict[str, Any]]:
    """Sort voice entries by start time and shift colliding lines forward so none overlap."""
    ordered = sorted(entries, key=lambda e: (float(e["start"]), float(e["duration_s"])))
    prev_end: float | None = None
    for e in ordered:
        st = float(e["start"])
        if prev_end is not None and st < prev_end + min_gap_s:
            new_st = round(prev_end + min_gap_s, 3)
            print(
                f"[conform] shifted voice {str(e.get('text') or '')[:20]!r} from {st:.2f}s to {new_st:.2f}s (overlap)",
                flush=True,
            )
            e["start"] = new_st
            st = new_st
        prev_end = st + float(e["duration_s"])
    return ordered


def native_ambience_sources(
    shots: list[Shot],
    clip_paths: dict[str, Path],
    still_fallback_ids: set[str] | None = None,
    native_accomp: dict[str, Path] | None = None,
) -> list[Path | None]:
    """Use demucs accompaniment stem when available (any shot); else character-free native clip audio only."""
    still = still_fallback_ids or set()
    accomp = native_accomp or {}
    out: list[Path | None] = []
    for s in shots:
        ap = accomp.get(s.id)
        if ap is not None and Path(ap).is_file():
            out.append(Path(ap))
            continue
        p = clip_paths.get(s.id)
        if p is not None and s.keep_native_audio and not s.characters and s.id not in still:
            out.append(p)
        else:
            out.append(None)
    return out


def conform_film(
    *,
    plan: ShotPlan,
    state: StateStore,
    music_tracks: dict[int, Path],
    output_mp4: Path,
    srt_path: Path,
    contact_sheet_path: Path,
    report_path: Path,
    ffmpeg: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    is_film: bool = False,
    sound_design: dict[str, Any] | None = None,
    native_accomp: dict[str, Path] | None = None,
) -> dict[str, Any]:
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="anime_conform_") as td:
        work = Path(td)
        norm_clips: list[tuple[Path, Shot]] = []
        active_shots: list[Shot] = []
        clip_src_by_id: dict[str, Path] = {}
        still_fallback_ids: set[str] = set()

        for idx, shot in enumerate(plan.shots):
            rec = state.get(f"clip:{shot.id}")
            is_still = False
            if rec and rec.status == "done" and rec.local_path and Path(rec.local_path).is_file():
                src = Path(rec.local_path)
            else:
                kf_rec = state.get(f"kf:{shot.id}")
                if not kf_rec or kf_rec.status != "done" or not kf_rec.local_path or not Path(kf_rec.local_path).is_file():
                    continue
                still_src = work / f"still_{idx:04d}.mp4"
                _run_ffmpeg([
                    ffmpeg, "-y", "-nostdin",
                    "-loop", "1", "-i", str(kf_rec.local_path),
                    "-t", f"{shot.duration_s:.3f}",
                    "-vf", (
                        "scale=2112:1188:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
                        "zoompan=z='min(zoom+0.0005,1.05)':d=1:"
                        "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1920x1080:fps=24,"
                        "format=yuv420p,setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
                    ),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    str(still_src),
                ])
                src = still_src
                is_still = True
                still_fallback_ids.add(shot.id)
            dst = work / f"norm_{idx:04d}.mp4"
            vf = build_clip_vf(shot, width=width, height=height, fps=fps, is_film=is_film)
            trim_head = 0.0 if is_still else shot.trim_head_s
            _run_ffmpeg([
                ffmpeg, "-y", "-nostdin",
                "-ss", f"{trim_head:.3f}",
                "-i", str(src),
                "-t", f"{shot.duration_s:.3f}",
                "-vf", vf,
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                str(dst),
            ])
            norm_clips.append((dst, shot))
            active_shots.append(shot)
            clip_src_by_id[shot.id] = src

        if not norm_clips:
            raise RuntimeError("No completed video clips available to conform")

        # Build base concatenated silent video + title card (if last shot is present, append subtle card).
        body_video = work / "body.mp4"
        body_dur = _concat_with_transitions(ffmpeg, norm_clips, body_video, work)

        shot_starts, expected_body_dur = compute_shot_starts(active_shots)
        scale = 1.0
        if expected_body_dur > 0 and abs(body_dur - expected_body_dur) > 0.05:
            print(
                f"[conform] WARNING: concat body_dur {body_dur:.3f}s differs from expected {expected_body_dur:.3f}s",
                flush=True,
            )
            scale = body_dur / expected_body_dur
            shot_starts = [round(st * scale, 4) for st in shot_starts]
        shot_start_by_id = {s.id: st for s, st in zip(active_shots, shot_starts)}

        scene_windows: dict[int, tuple[float, float]] = {}
        voice_entries: list[dict[str, Any]] = []
        for shot, st in zip(active_shots, shot_starts):
            en = st + shot.duration_s * scale
            if shot.scene not in scene_windows:
                scene_windows[shot.scene] = (st, en)
            else:
                st0, en0 = scene_windows[shot.scene]
                scene_windows[shot.scene] = (min(st0, st), max(en0, en))

            # Place dialogue lines using explicit start_offset_s or sequential 0.25s lead + 0.18s gap.
            v_cursor = st + 0.25
            for dl in shot.dialogue:
                if dl.audio_path and Path(dl.audio_path).is_file() and dl.duration_s > 0:
                    line_start = (st + float(dl.start_offset_s)) if dl.start_offset_s is not None else v_cursor
                    voice_entries.append({
                        "audio_path": Path(dl.audio_path),
                        "start": max(0.0, line_start),
                        "duration_s": float(dl.duration_s),
                        "speaker": dl.speaker,
                        "text": display_text(dl.text),
                        "vo": bool(dl.vo),
                    })
                    v_cursor = line_start + dl.duration_s + 0.18

        voice_entries = resolve_voice_overlaps(voice_entries, min_gap_s=0.12)
        voice_segments: list[tuple[Path, float]] = [(e["audio_path"], float(e["start"])) for e in voice_entries]
        subtitle_cues: list[tuple[float, float, str, str, bool]] = [
            (float(e["start"]), float(e["start"]) + float(e["duration_s"]), str(e["speaker"]), str(e["text"]), bool(e["vo"]))
            for e in voice_entries
        ]

        native_sources = native_ambience_sources(
            active_shots, clip_src_by_id, still_fallback_ids, native_accomp=native_accomp
        )
        amb_slots: list[tuple[Path | None, float, float, int]] = [
            (nat, st, shot.duration_s * scale, shot.scene)
            for shot, st, nat in zip(active_shots, shot_starts, native_sources)
        ]

        font_path = find_cjk_font()
        title_dur = 2.8 if plan.title and font_path else 0.0
        final_silent = work / "silent_full.mp4"
        if title_dur > 0 and font_path:
            title_file = work / "title.txt"
            title_file.write_text(plan.title, encoding="utf-8")
            last_clip = norm_clips[-1][0]
            last_png = work / "last_frame.png"
            _run_ffmpeg([ffmpeg, "-y", "-nostdin", "-sseof", "-0.15", "-i", str(last_clip), "-frames:v", "1", str(last_png)])
            title_card = work / "title_card.mp4"
            font_esc = _escape_filter_path(font_path)
            txt_esc = _escape_filter_path(str(title_file))
            fsize = 76 if width >= height else 64
            _run_ffmpeg([
                ffmpeg, "-y", "-nostdin", "-loop", "1", "-i", str(last_png),
                "-t", f"{title_dur:.2f}",
                "-vf", (
                    f"gblur=sigma=18,colorbalance=rs=-0.04:gs=-0.02:bs=0.04,"
                    f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.32:t=fill,"
                    f"drawtext=fontfile='{font_esc}':textfile='{txt_esc}':"
                    f"x=(w-text_w)/2:y=(h-text_h)/2:fontsize={fsize}:fontcolor=white,"
                    f"fade=t=in:st=0:d=0.6,fade=t=out:st={max(0.2, title_dur - 0.6):.2f}:d=0.6,"
                    f"fps={fps},format=yuv420p"
                ),
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-pix_fmt", "yuv420p", str(title_card),
            ])
            lst = work / "with_title.txt"
            lst.write_text(
                f"file '{body_video.resolve().as_posix()}'\nfile '{title_card.resolve().as_posix()}'\n",
                encoding="utf-8",
            )
            _run_ffmpeg([ffmpeg, "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(final_silent)])
        else:
            final_silent.write_bytes(body_video.read_bytes())
        total_dur = body_dur + title_dur

        # Write subtitles & apply soft bloom + burned-in ASS subtitles.
        ass_path = work / "subs.ass"
        write_subtitles(subtitle_cues, srt_path, ass_path, width=width, height=height)
        graded_video = work / "graded.mp4"
        bloom_fg = build_bloom_filtergraph(width, height)
        if subtitle_cues:
            ass_esc = _escape_filter_path(str(ass_path))
            bloom_fg = bloom_fg.replace("[vout]", f",subtitles='{ass_esc}'[vout]")
        _run_ffmpeg([
            ffmpeg, "-y", "-nostdin", "-i", str(final_silent),
            "-filter_complex", bloom_fg,
            "-map", "[vout]", "-an", "-c:v", "libx264", "-profile:v", "high",
            "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", str(graded_video),
        ])

        # Build voice track
        voice_wav = work / "voice_all.wav"
        has_voice = bool(voice_segments)
        if has_voice:
            inputs = []
            filt = []
            labels = []
            for i, (vp, st) in enumerate(voice_segments):
                inputs.extend(["-i", str(vp)])
                ms = max(0, int(round(st * 1000)))
                filt.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,adelay={ms}|{ms}[v{i}]")
                labels.append(f"[v{i}]")
            filt.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,apad,atrim=0:{total_dur:.3f}[vout]")
            _run_ffmpeg(
                [ffmpeg, "-y", "-nostdin", *inputs, "-filter_complex", ";".join(filt), "-map", "[vout]", "-t", f"{total_dur:.3f}", str(voice_wav)],
                timeout_s=180,
            )

        # Build music bed track
        music_wav = work / "music_all.wav"
        placed_music = [(music_tracks[sc], scene_windows[sc][0]) for sc in sorted(music_tracks) if sc in scene_windows and music_tracks[sc].is_file()]
        has_music = bool(placed_music)
        if has_music:
            inputs = []
            filt = []
            labels = []
            for i, (mp, st) in enumerate(placed_music):
                inputs.extend(["-i", str(mp)])
                ms = max(0, int(round(st * 1000)))
                filt.append(f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo,adelay={ms}|{ms}[m{i}]")
                labels.append(f"[m{i}]")
            filt.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,apad,atrim=0:{total_dur:.3f}[mout]")
            _run_ffmpeg(
                [ffmpeg, "-y", "-nostdin", *inputs, "-filter_complex", ";".join(filt), "-map", "[mout]", "-t", f"{total_dur:.3f}", str(music_wav)],
                timeout_s=180,
            )

        # Build ambience track: either resolved CC0 sound design (beds + spots + character-free sync layer)
        # or donor-filled character-free native ambience fallback.
        amb_wav = work / "amb_all.wav"
        has_amb = False
        amb_parts: list[tuple[Path, float]] = []

        if sound_design:
            has_accomp = bool(native_accomp)
            bed_base_lufs = float(sound_design.get("bed_lufs", -27.0)) + (-4.0 if has_accomp else 0.0)
            spot_base_lufs = float(sound_design.get("spot_lufs", -20.0))
            native_sync_lufs = -28.0 if has_accomp else float(sound_design.get("native_sync_lufs", -32.0))

            for bi, bed in enumerate(sound_design.get("beds") or []):
                src_p = Path(str(bed.get("local_path") or ""))
                if not src_p.is_file():
                    continue
                scenes = [int(sc) for sc in (bed.get("scenes") or []) if int(sc) in scene_windows]
                if not scenes:
                    continue
                win_start = min(scene_windows[sc][0] for sc in scenes)
                win_end = max(scene_windows[sc][1] for sc in scenes)
                window = max(0.5, win_end - win_start)
                target_lufs = bed_base_lufs + float(bed.get("gain_db", 0.0))
                src_dur = float(bed.get("source_duration_s") or 0.0)
                part = work / f"bed_{bi:04d}.wav"
                cmd = [ffmpeg, "-y", "-nostdin", "-stream_loop", "-1"]
                if bed.get("start_s") is not None:
                    cmd.extend(["-ss", f"{max(0.0, float(bed['start_s'])):.3f}"])
                elif src_dur >= window + 4.0:
                    cmd.extend(["-ss", "2"])
                fade_d = min(0.8, window * 0.25)
                cmd.extend([
                    "-i", str(src_p),
                    "-t", f"{window:.3f}",
                    "-af", (
                        f"loudnorm=I={target_lufs:.1f}:TP=-6:LRA=7,"
                        f"afade=t=in:st=0:d={fade_d:.3f},"
                        f"afade=t=out:st={max(0.05, window - fade_d):.3f}:d={fade_d:.3f}"
                    ),
                    "-ar", "48000", "-ac", "2", str(part),
                ])
                try:
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=120)
                except subprocess.TimeoutExpired:
                    print(f"[conform] bed {bed.get('id')} timed out after 120s; skipping", flush=True)
                    continue
                if proc.returncode == 0 and part.is_file() and part.stat().st_size > 100:
                    amb_parts.append((part, win_start))

            for si, spot in enumerate(sound_design.get("spots") or []):
                src_p = Path(str(spot.get("local_path") or ""))
                shot_id = str(spot.get("shot") or "")
                if not src_p.is_file() or shot_id not in shot_start_by_id:
                    continue
                st = max(0.0, shot_start_by_id[shot_id] + float(spot.get("offset_s", 0.0)))
                max_s = max(0.2, float(spot.get("max_s", 2.0)))
                target_lufs = spot_base_lufs + float(spot.get("gain_db", 0.0))
                part = work / f"spot_{si:04d}.wav"
                cmd = [
                    ffmpeg, "-y", "-nostdin", "-i", str(src_p),
                    "-af", (
                        f"silenceremove=start_periods=1:start_threshold=-40dB,"
                        f"atrim=0:{max_s:.3f},"
                        f"loudnorm=I={target_lufs:.1f}:TP=-3,"
                        f"afade=t=out:st={max(0.05, max_s - 0.15):.3f}:d=0.15"
                    ),
                    "-ar", "48000", "-ac", "2", "-t", f"{max_s:.3f}", str(part),
                ]
                try:
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=120)
                except subprocess.TimeoutExpired:
                    print(f"[conform] spot {spot.get('id')} timed out after 120s; skipping", flush=True)
                    continue
                if proc.returncode == 0 and part.is_file() and part.stat().st_size > 100:
                    amb_parts.append((part, st))

            for ni, (native_src, st, dur, _sc) in enumerate(amb_slots):
                if native_src is None:
                    continue
                part = work / f"nat_{ni:04d}.wav"
                try:
                    proc = subprocess.run(
                        [
                            ffmpeg, "-y", "-nostdin", "-i", str(native_src), "-t", f"{dur:.3f}",
                            "-af", (
                                f"loudnorm=I={native_sync_lufs:.1f}:TP=-6:LRA=7,"
                                f"afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.1, dur - 0.35):.3f}:d=0.35"
                            ),
                            "-ar", "48000", "-ac", "2", str(part),
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        check=False,
                        timeout=120,
                    )
                except subprocess.TimeoutExpired:
                    print(f"[conform] native sync segment {ni} ({native_src.name}) timed out after 120s; skipping", flush=True)
                    continue
                if proc.returncode == 0 and part.is_file() and part.stat().st_size > 100:
                    amb_parts.append((part, st))
        else:
            # Donor fill only from character-free native ambience sources.
            ambience_segments: list[tuple[Path, float, float]] = []
            all_donors = [(i, p) for i, (p, _st, _d, _sc) in enumerate(amb_slots) if p is not None]
            for i, (native_src, st, dur, sc) in enumerate(amb_slots):
                if native_src is not None:
                    ambience_segments.append((native_src, st, dur))
                    continue
                prev_same = [p for j, (p, _s2, _d2, sc2) in enumerate(amb_slots) if j < i and sc2 == sc and p is not None]
                next_same = [p for j, (p, _s2, _d2, sc2) in enumerate(amb_slots) if j > i and sc2 == sc and p is not None]
                donor = prev_same[-1] if prev_same else (next_same[0] if next_same else None)
                if donor is None and all_donors:
                    donor = min(all_donors, key=lambda pair: abs(pair[0] - i))[1]
                if donor is not None:
                    ambience_segments.append((donor, st, dur))

            for i, (sp, st, dur) in enumerate(ambience_segments):
                part = work / f"amb_{i:04d}.wav"
                try:
                    proc = subprocess.run(
                        [
                            ffmpeg, "-y", "-nostdin", "-i", str(sp), "-t", f"{dur:.3f}",
                            "-af", (
                                "loudnorm=I=-24:TP=-3:LRA=7,"
                                f"afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.1, dur - 0.35):.3f}:d=0.35"
                            ),
                            "-ar", "48000", "-ac", "2", str(part),
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        check=False,
                        timeout=120,
                    )
                except subprocess.TimeoutExpired:
                    print(f"[conform] ambience segment {i} ({sp.name}) timed out after 120s; skipping", flush=True)
                    continue
                if proc.returncode == 0 and part.is_file() and part.stat().st_size > 100:
                    amb_parts.append((part, st))

        if amb_parts:
            inputs = []
            filt = []
            labels = []
            for i, (ap, st) in enumerate(amb_parts):
                inputs.extend(["-i", str(ap)])
                ms = max(0, int(round(st * 1000)))
                filt.append(f"[{i}:a]adelay={ms}|{ms}[a{i}]")
                labels.append(f"[a{i}]")
            filt.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,apad,atrim=0:{total_dur:.3f}[aout]")
            _run_ffmpeg(
                [ffmpeg, "-y", "-nostdin", *inputs, "-filter_complex", ";".join(filt), "-map", "[aout]", "-t", f"{total_dur:.3f}", str(amb_wav)],
                timeout_s=180,
            )
            has_amb = amb_wav.is_file()

        # Persist stems for VAD / QA inspection before temp dir cleanup.
        stems_dir = output_mp4.parent / "stems"
        if has_voice and voice_wav.is_file():
            stems_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(voice_wav, stems_dir / "voice.wav")
        if has_amb and amb_wav.is_file():
            stems_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(amb_wav, stems_dir / "amb.wav")

        # Final audio mix + mux
        audio_inputs: list[str] = []
        if has_voice:
            audio_inputs.extend(["-i", str(voice_wav)])
        if has_music:
            audio_inputs.extend(["-i", str(music_wav)])
        if has_amb:
            audio_inputs.extend(["-i", str(amb_wav)])
        mix_fg, a_map = build_audio_duck_filtergraph(
            has_voice=has_voice, has_music=has_music, has_ambience=has_amb, total_duration=total_dur
        )
        # Shift audio stream indices by +1 because [0] is graded_video.
        shifted_fg = mix_fg.replace("[2:a]", "[3:a]").replace("[1:a]", "[2:a]").replace("[0:a]", "[1:a]")
        if not (has_voice or has_music or has_amb):
            final_cmd = [
                ffmpeg, "-y", "-nostdin", "-i", str(graded_video),
                "-f", "lavfi", "-t", f"{total_dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(output_mp4),
            ]
        else:
            final_cmd = [
                ffmpeg, "-y", "-nostdin", "-i", str(graded_video), *audio_inputs,
                "-filter_complex", shifted_fg,
                "-map", "0:v", "-map", a_map,
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(output_mp4),
            ]
        _run_ffmpeg(final_cmd)

        # Contact sheet
        _build_contact_sheet(ffmpeg, norm_clips, contact_sheet_path, work)

    # Report
    shot_rows = []
    for s in plan.shots:
        kf = state.get(f"kf:{s.id}")
        cl = state.get(f"clip:{s.id}")
        shot_rows.append({
            "id": s.id,
            "scene": s.scene,
            "size": s.size,
            "hero": s.hero,
            "duration_s": s.duration_s,
            "keyframe_status": kf.status if kf else "missing",
            "keyframe_qc": kf.qc.get("overall") if kf else None,
            "clip_status": "still_fallback" if s.id in still_fallback_ids else (cl.status if cl else "missing"),
            "clip_model": cl.model if cl else None,
            "clip_qc": cl.qc.get("overall") if cl else None,
            "credits": cl.credits if cl else 0,
            "flagged": bool((kf and kf.flagged) or (cl and cl.flagged)),
            "flag_reason": ";".join(x for x in ((kf.flag_reason if kf else None), (cl.flag_reason if cl else None)) if x) or None,
        })
    report = {
        "title": plan.title,
        "output_mp4": str(output_mp4),
        "srt_path": str(srt_path),
        "contact_sheet_path": str(contact_sheet_path),
        "duration_s": round(total_dur, 2),
        "width": width,
        "height": height,
        "fps": fps,
        "credits_spent": int(state.meta.get("credits_spent") or 0),
        "credits_cap": int(state.meta.get("credits_cap") or 0),
        "state_summary": state.summary(),
        "needs_reconcile": state.needs_reconcile_list(),
        "shots": shot_rows,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
