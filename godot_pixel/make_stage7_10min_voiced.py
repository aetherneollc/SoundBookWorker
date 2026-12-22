#!/usr/bin/env python3
"""A voice-timed pixel episode with a voice, a score and burned-in subtitles.

The panel writes the story as a manifest of shots (export_stage7_10min_manifest.mjs). This
script takes that manifest and turns it into a film a person can watch and hear:

    manifest -> stage (120 shots, 14400 frames, 600 s)
             -> one spoken line per caption, in Chinese
             -> a score that ducks under every line
             -> a finished MP4 with the captions burned in

Choose Edge for network synthesis or MOSS for an installed local model.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

GODOT_PIXEL = Path(__file__).resolve().parent
WORKER = GODOT_PIXEL.parent
CF = WORKER.parent / "SoundBookCF"
OUT = GODOT_PIXEL / "output" / "screenplays" / "apocalypse_10min_repair"
EXPORT = CF / "scripts" / "export_stage7_10min_manifest.mjs"
FPS = 24

# The voices of the speakers. A narrator reads the story; the people in it speak for
# themselves. The names are Edge's short names, which renderer/synthesize.py maps to
# Microsoft neural voices.
NARRATOR = "Weiguo"          # zh-CN-YunyangNeural
SPEAKERS = ["Junhao", "Zhiming", "Xiaoyu", "Yuewen"]
THEME = "apocalypse"


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(WORKER)
    return env


def _run(cmd: list[str], cwd: Path, label: str) -> float:
    started = time.perf_counter()
    print(f"[{label}] {' '.join(str(c) for c in cmd)}", flush=True)
    done = subprocess.run(cmd, cwd=cwd, env=_env(), text=True, encoding="utf-8", errors="replace")
    elapsed = time.perf_counter() - started
    if done.returncode != 0:
        raise SystemExit(f"{label} failed with exit {done.returncode} after {elapsed:.1f}s")
    print(f"[{label}] {elapsed:.1f}s", flush=True)
    return elapsed


def export_manifest(path: Path) -> dict:
    node = shutil.which("node") or "node"
    _run([node, "--experimental-strip-types", str(EXPORT), str(path)], CF, "export-manifest")
    return json.loads(path.read_text(encoding="utf-8"))


def compile_stage(manifest_path: Path, stage_path: Path) -> dict:
    if str(WORKER) not in sys.path:
        sys.path.insert(0, str(WORKER))
    os.environ["PYTHONPATH"] = str(WORKER)
    from renderer.prepare_pixel_story import build_pixel_stage

    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    started = time.perf_counter()
    stage = build_pixel_stage(doc, manifest_path.resolve().parent, None, stage_path)

    for member in doc.get("pixel_cast", []):
        if member.get("name") and member.get("id") in stage["cast"]:
            stage["cast"][member["id"]]["display_name"] = member["name"]
    captions = []
    lines = []
    for index, (shot, raw) in enumerate(zip(stage.get("shots") or [], doc.get("shots") or [])):
        text = str(raw.get("caption") or "").strip()
        if not text:
            continue
        captions.append({
            "start_frame": shot["start_frame"],
            "end_frame": shot["end_frame"],
            "text": text,
            "kind": "story",
        })
        lines.append({
            "index": index,
            "text": text,
            "start_frame": shot["start_frame"],
            "end_frame": shot["end_frame"],
            # Keep one narrator across cuts.
            "voice": NARRATOR,
            "speaker": "旁白" if index % 4 else "",
        })
    stage["captions"] = captions
    stage["title"] = doc.get("title")
    stage["opening"] = doc.get("opening")
    stage_path.write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")
    print(f"[compile] {time.perf_counter() - started:.1f}s frames={stage.get('total_frames')} "
          f"shots={len(stage.get('shots') or [])} captions={len(captions)}", flush=True)
    return stage


def speak_lines(lines: list[dict], voice_dir: Path, engine: str = "moss") -> list[dict]:
    """Give every line a voice, in parallel: the TTS is a network call, and a hundred and
    twenty of them one after another would take longer than the film itself.

    The lines are rendered straight through the renderer's own edge renderer rather than
    through a manifest of them: a manifest is one file, and a hundred and twenty threads
    writing to it would tear it apart.
    """
    voice_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    if engine == "moss":
        from voice_lines import speak

        results = [dict(line) for line in lines]
        if speak(results, language="zh", engine=engine) != engine:
            raise RuntimeError("MOSS-TTS-Nano is required for --voice moss")
        for line in results:
            line["voice_used"] = line["voice"]
    else:
        results = _speak_edge(lines, started)
    results.sort(key=lambda item: item["index"])
    from voice_lines import wav_seconds

    for number, item in enumerate(results):
        target = voice_dir / f"line_{number:03d}.wav"
        from render_night_stop import find_ffmpeg
        seconds = wav_seconds(Path(item["file"]))
        slot = (item["end_frame"] - item["start_frame"]) / FPS
        if seconds <= 0 or slot <= .35:
            raise ValueError(f"Invalid recording or slot for line {number}")
        tempo = ["-af",f"atempo={seconds/(slot-.35)}"] if seconds>slot-.27 else []
        subprocess.run([find_ffmpeg(),"-v","error","-y","-i",str(item["file"]),*tempo,
                        "-ar","48000","-ac","1",str(target)],check=True)
        item["file"] = target
        # Measure the WAV used in the mix, after any synthesizer trimming.
        item["seconds"] = wav_seconds(target)
    return results


def _speak_edge(lines: list[dict], started: float) -> list[dict]:
    if str(WORKER) not in sys.path:
        sys.path.insert(0, str(WORKER))
    from concurrent.futures import ThreadPoolExecutor

    from renderer.synthesize import edge_rate, edge_voice_names, render_edge_line, resolve_edge_voice

    cache_dir = GODOT_PIXEL / ".cache" / "voice"
    cache_dir.mkdir(parents=True, exist_ok=True)
    language, rate = "zh", edge_rate("zh")
    available = edge_voice_names()

    def one(item: dict) -> dict:
        # The short names are the studio's names for the voices; Edge knows them by their
        # full names, so they are mapped before they are asked for.
        voice = resolve_edge_voice(item["voice"], language, item.get("speaker") or "", available)
        used, output, _words, raw_duration, _source = render_edge_line(
            cache_dir, language, voice, item["text"], rate, item.get("speaker") or "",
        )
        seconds = float(raw_duration or 0.0)
        if seconds <= 0:
            from voice_lines import wav_seconds
            seconds = wav_seconds(Path(output))
        return {**item, "file": Path(output), "seconds": seconds, "voice_used": used}

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(one, lines):
            results.append(result)
            done = len(results)
            if done % 20 == 0 or done == len(lines):
                print(f"[voice] {done}/{len(lines)} lines, {time.perf_counter() - started:.1f}s", flush=True)
    return results


def cue_for(pixel: dict) -> str:
    """The music cue a shot asks for, from what the shot is for.

    The manifest says what each shot does -- a probe, a threat, a fight, a drive, the
    quiet after -- and the score follows the story rather than a clock.
    """
    role = str(pixel.get("narrative_role") or "")
    focus = str(pixel.get("focus") or "")
    if focus == "drive" or role == "vehicle_transition":
        return "chase"
    if role == "action_exchange":
        return "battle"
    if role == "aftermath_payoff":
        return "aftermath"
    if role in {"reveal_threat", "reaction_closeup"}:
        return "tension"
    if role == "credits":
        return "calm"
    return "calm"


def build_audio(stage: dict, manifest: dict, lines: list[dict], voice_dir: Path, stage_dir: Path) -> dict:
    """Put the voices and the score into the stage as audio tracks."""
    import music as music_module
    from render_night_stop import find_ffmpeg

    ffmpeg = find_ffmpeg()
    tracks = []
    speech_spans = []
    for item in lines:
        start_ms = round(item["start_frame"] * 1000 / FPS)
        length = int(item["seconds"] * 1000)
        tracks.append({
            "file": f"voice/{item['file'].name}",
            "start_ms": start_ms,
            "end_ms": start_ms + length,
            "volume": 1.0,
        })
        speech_spans.append((item["start_frame"], item["start_frame"] + int(item["seconds"] * FPS)))

    # The score: the film's shots, the stretches of time they cover, and the cue each asks
    # for, so the music changes with the story. The manifest does not carry a cue of its own;
    # what it carries is what each shot is for, and that is what the cue follows from.
    shot_cues = []
    from story_inserts import story_cues
    for shot, raw, mood in zip(stage.get("shots") or [], manifest.get("shots") or [], story_cues(manifest)):
        cue = "chase" if shot.get("drive_fpv") else mood or cue_for(raw.get("pixel") or {})
        place = str((raw.get("pixel") or {}).get("scene_id") or "")
        if mood == "tension" and shot.get("map_scale_applied"):
            place = "radio_room"
        shot_cues.append((int(shot["start_frame"]), int(shot["end_frame"]), cue, place))
    score_path = stage_dir / "music.wav"
    written = music_module.write(
        score_path, THEME, shot_cues, speech_spans, int(stage["total_frames"]), ffmpeg, fps=FPS,
    )
    if written:
        tracks.append({
            "file": "music.wav",
            "start_ms": 0,
            "volume": 0.34,
            "loop": True,
        })
        (stage_dir / "music.json").write_text(json.dumps(written["cues"], ensure_ascii=False, indent=2),
                                               encoding="utf-8")
        print(f"[music] {len(written['cues'])} cues", flush=True)
    else:
        print("[music] no score written (the world has no music to score with)", flush=True)
    stage["audio_tracks"] = tracks
    return {"tracks": len(tracks), "score": written}


def render(stage_path: Path, output: Path, cache: Path, qc: Path, render_mode: str) -> tuple[float, dict]:
    cmd = [
        sys.executable,
        str(GODOT_PIXEL / "render_pixel_story.py"),
        str(stage_path),
        str(output),
        "--aspect", "landscape",
        "--mode", "production",
        "--render-mode", render_mode,
        "--shot-cache", str(cache),
        "--qc", str(qc),
    ]
    started = time.perf_counter()
    print(f"[render] {output.name}", flush=True)
    done = subprocess.run(cmd, cwd=GODOT_PIXEL, env=_env())
    elapsed = time.perf_counter() - started
    if done.returncode != 0:
        raise SystemExit(f"render failed with exit {done.returncode} after {elapsed:.1f}s")
    report = json.loads(qc.read_text(encoding="utf-8"))
    print(f"[render] {output.name} wall={elapsed:.1f}s "
          f"hits={report.get('cache_hits')} misses={report.get('cache_misses')}", flush=True)
    return elapsed, report


def contact_sheet(video: Path, target: Path, total_frames: int) -> None:
    from render_night_stop import find_ffmpeg

    ffmpeg = find_ffmpeg()
    frames = [round(i / 16 * 0.99 * (total_frames - 1)) for i in range(16)]
    select = "+".join(f"eq(n,{frame})" for frame in frames)
    vf = f"select='{select}',scale=320:180,tile=4x4"
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
                    "-vf", vf, "-frames:v", "1", str(target)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--render-mode", choices=("native_720p", "realism", "pixel"), default="pixel")
    parser.add_argument("--voice", choices=("edge", "moss"), default="moss")
    parser.add_argument("--compile-only", action="store_true", help="Validate and prepare the stage without TTS or rendering.")
    args = parser.parse_args()

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "cf_manifest.json"
    stage_path = out / "stage.json"
    voice_dir = out / "voice"
    cache = out / "shot_cache"

    manifest = export_manifest(manifest_path)
    stage = compile_stage(manifest_path, stage_path)
    total = int(stage["total_frames"])
    if total != 14400:
        raise SystemExit(f"total_frames {total} != 14400")
    if args.compile_only:
        return

    lines = compile_lines(manifest, stage)
    voiced = speak_lines(lines, voice_dir, args.voice)
    from manifest_direction import direct_manifest
    report = direct_manifest(stage, stage_path.parent / stage["library"])
    if not report["ok"]:
        raise ValueError(report["blockers"])
    from voice_edit import install_opening, cut_to_voice, add_road_audio
    install_opening(stage)
    if manifest.get("edit_to_voice", True):
        total = cut_to_voice(stage, voiced)
    from performance_gate import repair_stage
    report = repair_stage(stage, {}, stage_path.parent / stage["library"])
    if not report["ok"]:
        raise ValueError(report["blockers"])
    stage["voice_engine"] = args.voice
    audio = build_audio(stage, manifest, voiced, voice_dir, stage_path.parent)
    add_road_audio(stage, stage_path.parent)
    from story_inserts import direct_inserts, cue_inserts
    direct_inserts(stage,manifest)
    cue_inserts(stage,stage_path.parent)
    from map_direction import settlement_audio
    settlement_audio(stage,stage_path.parent)
    from story_inserts import radio_reply
    from render_night_stop import find_ffmpeg
    radio_reply(stage,stage_path.parent,find_ffmpeg())
    stage_path.write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")

    video = out / "apocalypse_voice_cut.mp4" if total != 14400 else out / "apocalypse_10min.mp4"
    wall, report = render(stage_path, video, cache, out / "render_qc.json", args.render_mode)
    contact_sheet(video, out / "contact_16.png", total)
    print(json.dumps({
        "shots": len(stage["shots"]),
        "frames": total,
        "seconds": total / FPS,
        "lines": len(voiced),
        "audio_tracks": audio["tracks"],
        "render_wall_s": round(wall, 1),
        "cache_hits": report.get("cache_hits"),
        "cache_misses": report.get("cache_misses"),
    }, ensure_ascii=False), flush=True)


def compile_lines(manifest: dict, stage: dict) -> list[dict]:
    """The lines to be spoken, taken from the manifest's captions and placed on the frames
    of the shots they belong to."""
    lines = []
    for index, (shot, raw) in enumerate(zip(stage.get("shots") or [], manifest.get("shots") or [])):
        text = str(raw.get("caption") or "").strip()
        if not text:
            continue
        lines.append({
            "index": index,
            "text": text,
            "start_frame": int(shot["start_frame"]),
            "end_frame": int(shot["end_frame"]),
            "voice": NARRATOR,
        })
    return lines


if __name__ == "__main__":
    main()
