"""Prepare the two original Floor Seven fixtures and their offline Mandarin audio."""

import argparse
import hashlib
import json
import math
import random
import shutil
import subprocess
import wave
from array import array
from pathlib import Path

from render_pixel_story import FPS, find_ffmpeg, validate_stage

ROOT = Path(__file__).resolve().parent
RATE = 24_000


def actor(name, start, end=None, facing=1, action="idle"):
    return {"id": name, "x_from": start, "x_to": start if end is None else end, "facing": facing, "action": action}


def event(second, op, **details):
    return {"frame": round(second * FPS), "op": op, **details}


def shot(number, start, end, room, focus, camera, subjects, *events, portrait=None):
    return {"id": f"S{number:02}", "start_frame": round(start * FPS), "end_frame": round(end * FPS),
            "set_id": room, "focus": focus, "camera": {"landscape": camera, "portrait": portrait or camera},
            "actors": list(subjects), "events": list(events)}


def pilot():
    station, hall, lab = "duty_station", "service_hall", "equipment_room"
    l, c = "linlan", "chen"
    shots = [
        shot(1, 0, 4, station, "radio", "insert", [actor(l, 112, action="react"), actor(c, 184, facing=-1)],
             event(1.25, "radio_call")),
        shot(2, 4, 8, station, l, "action", [actor(l, 112, action="turn"), actor(c, 184, facing=-1, action="react")]),
        shot(3, 8, 14, hall, l, "establish", [actor(l, 137, 231, action="walk"), actor(c, 101, 202, action="walk")]),
        shot(4, 14, 20, hall, "card_reader", "action", [actor(l, 231, 264, action="walk"), actor(c, 202, 298, action="walk")],
             event(15.2, "alarm"), portrait="establish"),
        shot(5, 20, 26, hall, "door_A", "insert", [actor(l, 264, action="turn"), actor(c, 298, action="reach")]),
        shot(6, 26, 33, hall, c, "action", [actor(l, 264, action="reach"), actor(c, 298, facing=-1, action="reach")],
             event(29.25, "prop_transfer", prop="access_card", **{"from": l, "to": c})),
        shot(7, 33, 40, hall, "card_reader", "insert", [actor(l, 264), actor(c, 298, 318, action="walk")]),
        shot(8, 40, 47, hall, "card_reader", "action", [actor(l, 264, action="react"), actor(c, 318, action="use")],
             event(42.25, "prop_use", prop="access_card", actor=c, target="card_reader"),
             event(42.5, "set_state", target="door_A", state="open")),
        shot(9, 47, 53, lab, c, "establish", [actor(l, 235, 278, action="walk"), actor(c, 268, 317, action="walk")]),
        shot(10, 53, 59, lab, "recorder", "insert", [actor(l, 307, action="turn"), actor(c, 332, action="reach")],
             event(54.75, "recorder_reveal")),
        shot(11, 59, 66, lab, l, "reaction", [actor(l, 307, action="react"), actor(c, 332, action="turn")]),
        shot(12, 66, 72, lab, "recorder", "action", [actor(l, 307, action="reach"), actor(c, 332, action="react")],
             event(68.5, "alarm")),
    ]
    lines = [
        (1.35, 3.9, "Yaoyao", "七层有人。请开门。"),
        (4.52, 7.8, "Kangkang", "七层？那层停用三个月了。"),
        (9.16, 13.6, "Huihui", "呼叫只响了一次。先去看门禁。"),
        (15.72, 19.5, "Kangkang", "灯在闪。线路还通着。"),
        (20.6, 25.7, "Huihui", "最后一条进门记录，是我们上次封楼。"),
        (26.75, 29.0, "Huihui", "给，你拿我的卡。"),
        (30.0, 32.8, "Kangkang", "好。你看住走廊。"),
        (34.1, 39.0, "Huihui", "等一下。读卡器刚才自己亮过。"),
        (43.85, 46.8, "Kangkang", "门开了。里面有人吗？"),
        (48.2, 52.9, "Huihui", "桌上那台记录仪，还在工作。"),
        (54.8, 58.4, "Kangkang", "下一次呼叫……一分钟后？"),
        (59.55, 65.15, "Huihui", "往后听。这是刚才的那句话。"),
        (68.65, 70.6, "Yaoyao", "七层有人。"),
        (70.85, 72.0, "Huihui", "别开门。"),
    ]
    sounds = [(1.25, "radio"), (15.2, "alarm"), (29.25, "cloth"), (42.25, "reader"),
              (42.5, "door"), (54.75, "reader"), (68.5, "radio")]
    for start, end in [(8, 20), (34, 39), (47, 52)]:
        sounds.extend((frame / FPS, "step") for frame in range(round(start * FPS) + 7, round(end * FPS), 21))
    return shots, lines, sounds


def sequel():
    l, c, lab = "linlan", "chen", "equipment_room"
    return [
        shot(1, 0, 6, lab, "recorder", "insert", [actor(l, 307), actor(c, 332, action="reach")], event(1, "recorder_reveal")),
        shot(2, 6, 12, lab, c, "action", [actor(l, 307, action="react"), actor(c, 332, action="turn")]),
        shot(3, 12, 19, "service_hall", l, "establish", [actor(l, 266, 180, -1, "walk"), actor(c, 306, 216, -1, "walk")]),
        shot(4, 19, 24, "duty_station", "radio", "insert", [actor(l, 112, action="react"), actor(c, 173, facing=-1)], event(20, "radio_call")),
    ], [
        (1.0, 5.4, "Kangkang", "记录仪上的倒计时停住了。"),
        (7.0, 11.7, "Huihui", "把门留在原样。我们回值班室。"),
        (13.3, 18.15, "Kangkang", "刚才那个人，还会不会再打来？"),
        (20.15, 23.7, "Yaoyao", "收到。不要回头。"),
    ], [(1, "reader"), (13, "step"), (14, "step"), (15, "step"), (16, "step"), (20, "radio")]


def write_fx(path, kind):
    sounds = {"ambient": (4.0, 51, 0.06), "radio": (0.31, 860, 0.11), "alarm": (0.45, 370, 0.08),
              "cloth": (0.17, 98, 0.06), "reader": (0.19, 1160, 0.20), "door": (1.05, 67, 0.13), "step": (0.12, 90, 0.07)}
    duration, pitch, level = sounds[kind]
    rng = random.Random(kind)
    values = array("h")
    for i in range(round(RATE * duration)):
        t = i / RATE
        envelope = 1 if kind == "ambient" else min(1, t * 120) * math.exp(-t * 4 / duration)
        tone = math.sin(math.tau * pitch * t)
        noise = rng.uniform(-1, 1)
        values.append(round(30_000 * level * envelope * (tone * 0.58 + noise * 0.32)))
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, RATE, len(values), "NONE", ""))
        audio.writeframes(values.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--episode", type=int, choices=(1, 2), default=1)
    parser.add_argument("--skip-voice", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    audio_root = output / "audio"
    audio_root.mkdir(exist_ok=True)
    shots, lines, sounds = pilot() if args.episode == 1 else sequel()
    tracks = [{"file": "audio/ambient.wav", "start_ms": 0, "volume": 0.36, "loop": True, "fade_in": 0.4, "fade_out": 0.4}]
    for kind in {"ambient"} | {kind for _, kind in sounds}:
        write_fx(audio_root / f"{kind}.wav", kind)
    tracks.extend({"file": f"audio/{kind}.wav", "start_ms": round(at * 1000), "volume": 0.68} for at, kind in sounds)
    voice_lines = []
    captions = []
    for i, (start, end, voice, line) in enumerate(lines, 1):
        start_frame, end_frame = round(start * FPS), round(end * FPS)
        captions.append({"start_frame": start_frame, "end_frame": end_frame, "text": line})
        relative = f"audio/line-{i:02}.wav"
        voice_lines.append({"voice": voice, "text": line, "path": str(output / relative)})
        if not args.skip_voice:
            tracks.append({"file": relative, "start_ms": round(start_frame * 1000 / FPS), "volume": 1.15})
    if not args.skip_voice:
        voice_input = output / "voice-lines.json"
        voice_input.write_text(json.dumps(voice_lines, ensure_ascii=False), encoding="utf-8")
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "speak_pilot.ps1"), str(voice_input)], check=True)
        for voice_line, cue in zip(voice_lines, captions, strict=True):
            clip = Path(voice_line["path"])
            with wave.open(str(clip), "rb") as audio:
                seconds = audio.getnframes() / audio.getframerate()
            available = (cue["end_frame"] - cue["start_frame"]) / FPS - 0.04
            if seconds > available:
                fit = clip.with_suffix(".fitted.wav")
                subprocess.run([find_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                                "-af", f"atempo={seconds / available:.6f}", str(fit)], check=True)
                fit.replace(clip)
    source = output / "original-art.gd"
    shutil.copyfile(ROOT / "story_art.gd", source)
    lock = output / "assets.lock.json"
    lock.write_text(json.dumps({"assets": [{"path": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                                           "author": "AetherNeo", "source": "original procedural pixel art"}]}, indent=2), encoding="utf-8")
    stage = {"schema_version": 1, "renderer": "godot_pixel", "fps": FPS, "total_frames": shots[-1]["end_frame"],
             "initial_state": {"card_owner": "linlan", "door_open": args.episode == 2},
             "shots": shots, "captions": captions, "audio_tracks": tracks,
             "asset_lock": {"path": lock.name, "sha256": hashlib.sha256(lock.read_bytes()).hexdigest()}}
    validate_stage(stage, output)
    (output / "pixel_stage.json").write_text(json.dumps(stage, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "THIRD_PARTY_ASSETS.md").write_text("Original project artwork and synthesized sound effects.\nMandarin pilot voice: Microsoft Windows Speech synthesis.\n", encoding="utf-8")


if __name__ == "__main__":
    main()
