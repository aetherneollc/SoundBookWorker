"""Render the original Night Stop scene to a browser-playable MP4."""

import argparse
import math
import os
import random
import shutil
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path

FPS = 24
FRAME_COUNT = 288
SAMPLE_RATE = 48_000
ROOT = Path(__file__).resolve().parent


def write_soundtrack(path: Path) -> None:
    rng = random.Random(3007)
    samples = array("h")
    phase = 0.0
    road = 0.0
    for index in range(SAMPLE_RATE * FRAME_COUNT // FPS):
        time = index / SAMPLE_RATE
        noise = rng.uniform(-1, 1)
        road = 0.96 * road + 0.04 * noise
        ambient = 0.051 * road + 0.016 * noise
        ambient += 0.014 * math.sin(math.tau * 49.8 * time)
        motor = 0.0
        if 0.82 <= time < 3.85:
            speed = min(1.0, (time - 0.82) / 0.65) * min(1.0, (3.85 - time) / 1.35)
            phase += math.tau * (31 + 26 * speed) / SAMPLE_RATE
            motor = speed * (0.145 * math.sin(phase) + 0.064 * math.sin(2 * phase) + 0.028 * math.sin(5 * phase) + 0.06 * road)
        detail = 0.0
        for beat in (3.86, 4.22, 4.61, 5.01, 5.40, 9.46, 9.85, 10.23, 10.60):
            age = time - beat
            if 0 <= age < 0.11:
                detail += math.exp(-37 * age) * (0.072 * noise + 0.023 * math.sin(math.tau * 135 * age))
        bell_age = time - 10.73
        if 0 <= bell_age < 1.0:
            detail += 0.050 * math.exp(-6.2 * bell_age) * (
                math.sin(math.tau * 740 * bell_age) + 0.45 * math.sin(math.tau * 1110 * bell_age)
            )
        fade = max(0.0, min(1.0, time / 0.14, (12.0 - time) / 0.36))
        samples.append(round(32767 * fade * (ambient + motor + detail)))
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, len(samples), "NONE", ""))
        wav.writeframes(samples.tobytes())


def find_godot() -> str:
    executable = shutil.which("godot_console") if os.name == "nt" else shutil.which("godot4")
    if executable:
        return executable
    godot = shutil.which("godot")
    if not godot:
        raise SystemExit("Godot 4 was not found. Supply --godot.")
    if os.name == "nt":
        console = Path(godot).with_name("Godot_v4.7.2-stable_win64_console.exe")
        if console.is_file():
            return str(console)
    return godot


def find_ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError as error:
        raise SystemExit("FFmpeg was not found. Supply --ffmpeg or install imageio-ffmpeg.") from error
    return get_ffmpeg_exe()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--portrait", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    width, height = (180, 320) if args.portrait else (320, 240)
    output = args.output.resolve()
    if output.suffix.lower() != ".mp4":
        parser.error("output must end in .mp4")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Movie Maker fixes the capture dimensions before the scene starts.
    # Stage its project settings using the selected logical canvas.
    with tempfile.TemporaryDirectory(prefix="night-stop-") as temp:
        stage = Path(temp)
        for asset in ("night_stop.gd", "night_stop.tscn"):
            shutil.copyfile(ROOT / asset, stage / asset)
        (stage / "project.godot").write_text(f'''config_version=5
[application]
config/name="Night Stop"
run/main_scene="res://night_stop.tscn"
[display]
window/size/viewport_width={width}
window/size/viewport_height={height}
window/vsync/vsync_mode=0
window/stretch/mode="viewport"
[rendering]
renderer/rendering_method="gl_compatibility"
''', encoding="utf-8")
        command = [args.godot or find_godot(), "--path", str(stage), "--audio-driver", "Dummy",
                   "--write-movie", str(stage / "frame.png"), "--fixed-fps", str(FPS),
                   "--quit-after", str(FRAME_COUNT)]
        if os.name == "nt":
            command += ["--rendering-driver", "opengl3_angle"]
        if args.portrait:
            command += ["--", "--portrait"]
        subprocess.run(command, check=True)
        frames = sorted(stage.glob("frame[0-9]*.png"))
        if len(frames) != FRAME_COUNT:
            raise SystemExit(f"Godot wrote {len(frames)} frames; expected {FRAME_COUNT}.")
        audio = stage / "night-stop.wav"
        write_soundtrack(audio)
        subprocess.run([args.ffmpeg or find_ffmpeg(), "-hide_banner", "-loglevel", "error",
                        "-y", "-framerate", str(FPS), "-start_number", frames[0].stem[5:],
                        "-i", str(stage / "frame%08d.png"), "-i", str(audio),
                        "-vf", f"scale={width * 4}:{height * 4}:flags=neighbor",
                        "-c:v", "libx264", "-crf", "15", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                        str(output)], check=True)
    print(output)


if __name__ == "__main__":
    main()
