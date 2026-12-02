"""Render a versioned Godot pixel story to MP4, SRT, and a QC report."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

from render_night_stop import find_ffmpeg, find_godot

ROOT = Path(__file__).resolve().parent
FPS = 24
ACTORS = {"linlan", "chen"}
SETS = {"duty_station", "service_hall", "equipment_room"}
SHOTS = {"establish", "action", "insert", "reaction"}
ACTIONS = {"idle", "walk", "turn", "reach", "use", "react"}
FOCUS = ACTORS | {"radio", "card_reader", "door_A", "recorder"}
DIMENSIONS = {"landscape": (320, 180), "portrait": (180, 320)}


def require(valid, message):
    if not valid:
        raise ValueError(message)


def asset_file(root: Path, relative: str) -> Path:
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute(), "Asset path must be relative")
    path = (root / relative).resolve()
    require(path.is_relative_to(root) and path.is_file(), f"Missing or invalid asset {relative}")
    return path


def validate_stage(stage: dict, root: Path) -> None:
    require(isinstance(stage, dict) and stage.get("renderer") == "godot_pixel" and stage.get("schema_version") == 1, "Expected a godot_pixel v1 stage")
    total = stage.get("total_frames")
    require(stage.get("fps") == FPS and type(total) is int and 0 < total <= 24 * 60 * 60, "Invalid stage duration or frame rate")
    shots = stage.get("shots")
    require(isinstance(shots, list) and shots, "Stage requires shots")
    owner = stage.get("initial_state", {}).get("card_owner", "linlan")
    require(owner in ACTORS, "Unknown card owner")
    unlocked = bool(stage.get("initial_state", {}).get("door_open", False))
    end = 0
    ids = set()
    for shot in shots:
        start, end_frame = shot.get("start_frame"), shot.get("end_frame")
        camera = shot.get("camera", {})
        require(type(start) is int and start == end and type(end_frame) is int and start < end_frame <= total, "Non-contiguous shot ranges")
        require(isinstance(shot.get("id"), str) and shot["id"] and shot["id"] not in ids, "Missing or duplicate shot ID")
        ids.add(shot["id"])
        require(shot.get("set_id") in SETS and shot.get("focus") in FOCUS, f"Unknown set or focus in {shot['id']}")
        require(all(camera.get(aspect) in SHOTS for aspect in DIMENSIONS), f"Invalid camera in {shot['id']}")
        actors = shot.get("actors")
        require(isinstance(actors, list) and 1 <= len(actors) <= 2, "Each shot needs one or two actors")
        actor_ids = set()
        for actor in actors:
            actor_id = actor.get("id")
            require(actor_id in ACTORS and actor_id not in actor_ids, "Unknown or duplicate actor")
            actor_ids.add(actor_id)
            require(actor.get("facing") in (-1, 1) and actor.get("action") in ACTIONS, "Invalid actor facing or action")
            require(all(type(actor.get(axis)) in (int, float) and 24 <= actor[axis] <= 536 for axis in ("x_from", "x_to")), "Actor outside the scene")
        last_event = start - 1
        for event in shot.get("events", []):
            frame, op = event.get("frame"), event.get("op")
            require(type(frame) is int and start <= frame < end_frame and frame >= last_event, "Event outside the shot or out of order")
            last_event = frame
            if op == "prop_transfer":
                require(event.get("prop") == "access_card" and event.get("from") == owner and owner in actor_ids and event.get("to") in actor_ids - {owner}, "Invalid card transfer")
                owner = event["to"]
            elif op == "prop_use":
                require(event.get("prop") == "access_card" and event.get("actor") == owner and owner in actor_ids and event.get("target") == "card_reader", "Invalid card use")
                unlocked = True
            elif op == "set_state":
                require(event.get("target") == "door_A" and event.get("state") in {"open", "closed"} and (unlocked or event["state"] == "closed"), "Door requires a valid card use")
            else:
                require(op in {"radio_call", "recorder_reveal", "alarm"}, f"Unknown event {op}")
        end = end_frame
    require(end == total, "Shots must cover the full episode")
    last_caption = 0
    for cue in stage.get("captions", []):
        start, end = cue.get("start_frame"), cue.get("end_frame")
        require(type(start) is int and type(end) is int and last_caption <= start < end <= total and isinstance(cue.get("text"), str) and bool(cue["text"].strip()), "Missing or overlapping subtitle cue")
        last_caption = end
    for track in stage.get("audio_tracks", []):
        asset_file(root, track.get("file"))
        require(type(track.get("start_ms")) is int and 0 <= track["start_ms"] < total * 1000 / FPS, "Audio cue outside stage")
        level = track.get("volume", 1)
        require(type(level) in (int, float) and 0 <= level <= 2, "Invalid track volume")
        for property_name in ("fade_in", "fade_out"):
            seconds = track.get(property_name, 0)
            require(type(seconds) in (int, float) and 0 <= seconds <= total / FPS, f"Invalid {property_name}")
    if lock := stage.get("asset_lock"):
        path = asset_file(root, lock["path"])
        require(hashlib.sha256(path.read_bytes()).hexdigest() == lock.get("sha256"), "Asset lock checksum mismatch")
        for entry in json.loads(path.read_text(encoding="utf-8")).get("assets", []):
            if "path" in entry and "sha256" in entry:
                locked_asset = asset_file(root, entry["path"])
                require(hashlib.sha256(locked_asset.read_bytes()).hexdigest() == entry["sha256"], f"Asset checksum mismatch for {entry['path']}")


def timestamp(frame):
    ms = round(frame * 1000 / FPS)
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def make_subtitles(captions, target):
    cues = [
        f"{i}\n{timestamp(cue['start_frame'])} --> {timestamp(cue['end_frame'])}\n{cue['text'].strip()}"
        for i, cue in enumerate(captions, 1)
    ]
    target.write_text("\n\n".join(cues) + ("\n" if cues else ""), encoding="utf-8")


def audio_mix(stage, source_root):
    duration = stage["total_frames"] / FPS
    inputs = ["-f", "lavfi", "-t", str(duration), "-i", "anullsrc=r=48000:cl=stereo"]
    filters = []
    labels = ["[1:a]"]
    for idx, track in enumerate(stage.get("audio_tracks", []), 2):
        if track.get("loop"):
            inputs += ["-stream_loop", "-1"]
        inputs += ["-i", str(asset_file(source_root, track["file"]))]
        length = duration - track["start_ms"] / 1000
        chain = f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={length:.6f},volume={track.get('volume', 1)}"
        if fade := track.get("fade_in"):
            chain += f",afade=t=in:d={float(fade):.6f}"
        if fade := track.get("fade_out"):
            chain += f",afade=t=out:st={max(0, length - fade):.6f}:d={float(fade):.6f}"
        chain += f",adelay={track['start_ms']}:all=1[a{idx}]"
        filters.append(chain)
        labels.append(f"[a{idx}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.92:level=false:latency=true[mix]")
    return inputs, ";".join(filters)


def make_project(root, width, height):
    for filename in ("story_player.gd", "story_player.tscn", "story_art.gd"):
        shutil.copyfile(ROOT / filename, root / filename)
    (root / "project.godot").write_text(f'''config_version=5
[application]
config/name="Pixel Story"
run/main_scene="res://story_player.tscn"
[debug]
file_logging/enable_file_logging=false
[display]
window/size/viewport_width={width}
window/size/viewport_height={height}
window/vsync/vsync_mode=0
window/stretch/mode="viewport"
[rendering]
renderer/rendering_method="gl_compatibility"
textures/canvas_textures/default_texture_filter=0
''', encoding="utf-8")


def inspect_video(ffmpeg, video, stage, width, height, contact_sheet):
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-xerror", "-i", str(video), "-map", "0:v:0", "-map", "0:a:0",
         "-progress", "pipe:1", "-nostats", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    )
    streams = result.stderr.split("Stream mapping:", 1)[0]
    require("Video: h264" in streams and "Audio: aac" in streams, "Expected H.264 video and AAC audio")
    require(f"{width}x{height}" in streams and "24 fps" in streams, "Encoded resolution or frame rate is wrong")
    encoded_frames = int([line.split("=", 1)[1] for line in result.stdout.splitlines() if line.startswith("frame=")][-1])
    require(encoded_frames == stage["total_frames"], f"Encoded video has {encoded_frames} frames")
    anchors = {
        (shot["start_frame"] + shot["end_frame"]) // 2 for shot in stage["shots"]
    }
    anchors.update(event["frame"] for shot in stage["shots"] for event in shot.get("events", [])
                   if event["op"] in {"prop_transfer", "prop_use", "set_state"})
    indices = sorted(anchors)
    if len(indices) > 20:
        indices = [indices[round(i * (len(indices) - 1) / 19)] for i in range(20)]
    selection = "+".join(f"eq(n\\,{frame})" for frame in indices)
    rows = (len(indices) + 3) // 4
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
                    "-vf", f"select={selection},scale=240:-2:flags=neighbor,tile=4x{rows}:padding=4:margin=4:color=0x151b27",
                    "-frames:v", "1", str(contact_sheet)], check=True)
    return indices


def render(stage_file: Path, output: Path, aspect: str, godot: str, ffmpeg: str, qc: Path | None):
    source_root = stage_file.resolve().parent
    stage = json.loads(stage_file.read_text(encoding="utf-8-sig"))
    validate_stage(stage, source_root)
    width, height = DIMENSIONS[aspect]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="pixel-story-") as directory:
        work = Path(directory)
        make_project(work, width, height)
        (work / "stage.json").write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")
        command = [godot, "--path", str(work), "--audio-driver", "Dummy", "--write-movie", str(work / "frame.png"),
                   "--fixed-fps", str(FPS), "--quit-after", str(stage["total_frames"])]
        if os.name == "nt":
            command += ["--rendering-driver", "opengl3_angle"]
        command += ["--", aspect]
        rendered = subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        print(rendered.stdout, end="")
        if "SCRIPT ERROR" in rendered.stdout:
            raise RuntimeError("Godot reported a script error")
        frames = sorted(work.glob("frame[0-9]*.png"))
        require(len(frames) == stage["total_frames"], f"Expected {stage['total_frames']} frames, got {len(frames)}")
        subtitles = work / "episode.zh.srt"
        make_subtitles(stage.get("captions", []), subtitles)
        filters = f"scale={width * 4}:{height * 4}:flags=neighbor"
        if subtitles.stat().st_size:
            font = "Microsoft YaHei" if os.name == "nt" else "Noto Sans CJK SC"
            size = 17 if aspect == "landscape" else 11
            filters += f",subtitles=episode.zh.srt:force_style='FontName={font},FontSize={size},Outline=1.3,MarginV=15'"
        inputs, mix = audio_mix(stage, source_root)
        movie = work / "output.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-framerate", str(FPS), "-start_number",
                        frames[0].stem[5:], "-i", str(work / "frame%08d.png"), *inputs, "-filter_complex", mix,
                        "-map", "0:v:0", "-map", "[mix]", "-vf", filters, "-frames:v", str(len(frames)),
                        "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(movie)], cwd=work, check=True)
        contacts = work / "keyframes.jpg"
        sampled_frames = inspect_video(ffmpeg, movie, stage, width * 4, height * 4, contacts)
        shutil.copyfile(movie, output)
        shutil.copyfile(subtitles, output.with_suffix(".zh.srt"))
        shutil.copyfile(contacts, output.with_suffix(".keyframes.jpg"))
        if qc:
            qc = qc.resolve()
            qc.parent.mkdir(parents=True, exist_ok=True)
            report = {"renderer": "godot_pixel", "width": width * 4, "height": height * 4, "fps": FPS,
                      "frames": len(frames), "seconds": len(frames) / FPS, "decode_ok": True,
                      "captions": len(stage.get("captions", [])), "render_seconds": round(perf_counter() - started, 2),
                      "zoom_filter": "nearest", "aspect": aspect, "contact_sheet_frames": sampled_frames}
            qc.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--aspect", required=True, choices=tuple(DIMENSIONS))
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--qc", type=Path)
    args = parser.parse_args()
    render(args.stage, args.output, args.aspect, args.godot or find_godot(), args.ffmpeg or find_ffmpeg(), args.qc)


if __name__ == "__main__":
    main()
