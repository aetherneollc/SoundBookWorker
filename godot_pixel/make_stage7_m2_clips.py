#!/usr/bin/env python3
"""Stage 7 M2: three subtitle-free realism clips plus the M1 stills.

Every picture is rendered by:

    python render_pixel_story.py <stage> <mp4> --aspect landscape --render-mode realism
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from render_pixel_story import validate_stage_v2

ROOT = Path(__file__).resolve().parent
PASS = ROOT / "output" / "stage7" / "realism_pass"
CAST = PASS / "casting"
ACTOR = CAST / "actor"
SUV = CAST / "suv"
BG = CAST / "bg" / "outpost_bg_1920x1280.png"
MING = PASS / "phase2" / "ming"
WALL = MING / "ming_wall_bg_1920x1280.png"
STILLS = PASS / "stills"
CLIPS = PASS / "clips"
PROBE = PASS / "phase2" / "probes" / "probe_cockpit_realism.png"
FFMPEG = Path(r"D:\wordk\动态漫\SoundBookWorker\node_modules\@remotion\compositor-win32-x64-msvc\ffmpeg.exe")
FPS = 24
GROUND = 298
SCALE = 4
VEH_X = 210
CAM_X = 40
CAM_Y = 140
WALK_1 = (0, 30, 76)
WALK_2 = (30, 42, 19)

APOC_ENTER = 120
APOC_DRIVE = 132
APOC_EXIT = 72
APOC_TOTAL = APOC_ENTER + APOC_DRIVE + APOC_EXIT  # 13.5s
MING_TOTAL = 216  # 9.0s
CHASE_TOTAL = 240  # 10.0s


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\arial.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _track(start: int, end: int, action: str, x0: int, x1: int, facing: int = 1) -> dict:
    return {
        "start_frame": start,
        "end_frame": end,
        "action": action,
        "facing": facing,
        "dir": "side",
        "from": [x0, GROUND],
        "to": [x1, GROUND],
    }


def _camera(x: int, y: int = CAM_Y, pan: tuple[int, int] | None = None, portrait_x: int = 150) -> dict:
    landscape = {"x": x, "y": y, "zoom": 1}
    if pan is not None:
        landscape["pan_from"] = [pan[0], y]
        landscape["pan_to"] = [pan[1], y]
    return {"landscape": landscape, "portrait": {"x": portrait_x, "y": 0, "zoom": 1}}


def _drive_camera() -> dict:
    return _camera(0, 0, portrait_x=0)


def _base(total: int) -> dict:
    return {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": total,
        "output_mode": "production",
        "library": "library",
        "captions": [],
    }


def _fpv(steer: float = 0.0, **extra) -> dict:
    spec = {
        "mode": "car_fpv",
        "cockpit": True,
        "vehicle_id": "offroad_suv",
        "steer": steer,
        "speed": 12.0,
    }
    spec.update(extra)
    return spec


def grip_geometry() -> dict:
    manifest = _load(ACTOR / "actor_frames.json")
    meta = _load(SUV / "suv_hi_meta.json")
    actor_foot = manifest["actions"]["door_open"]["frames"][3]["foot"]
    hand = manifest["actions"]["door_open"]["frames"][3]["hand_tip"]
    suv_foot = meta["foot"]
    handle = meta["landmarks"]["door_handle"]
    handle_dx = int(handle[0]) - int(suv_foot[0])
    hand_dx = int(hand[0]) - int(actor_foot[0])
    best_delta = 0
    best_rank = 10**9
    for delta in range(-40, 5):
        err = delta * SCALE + hand_dx - handle_dx
        if abs(err) > 8:
            continue
        rank = abs(err - (-6))
        if rank < best_rank:
            best_rank = rank
            best_delta = delta
    stand_x = VEH_X + best_delta
    actor_top = GROUND * SCALE - int(actor_foot[1])
    suv_top = GROUND * SCALE - int(suv_foot[1])
    handle_c = (VEH_X * SCALE - int(suv_foot[0]) + int(handle[0]), suv_top + int(handle[1]))
    hand_c = (stand_x * SCALE - int(actor_foot[0]) + int(hand[0]), actor_top + int(hand[1]))
    err_x = hand_c[0] - handle_c[0]
    err_y = hand_c[1] - handle_c[1]
    if abs(err_x) > 8 or abs(err_y) > 8:
        raise RuntimeError(f"grip miss x={err_x} y={err_y}")
    walk_px = WALK_1[2] + WALK_2[2]
    return {
        "stand_x": stand_x,
        "start_x": stand_x - walk_px,
        "mid_x": stand_x - WALK_2[2],
        "handle_canvas": handle_c,
        "hand_canvas": hand_c,
        "err_x": err_x,
        "err_y": err_y,
        "ground_canvas": GROUND * SCALE,
    }


def _hold(actor: str, action: str, index: int, start: int, end: int) -> list[dict]:
    return [
        {"frame": frame, "op": "hi_action", "actor": actor, "hi_action": action, "hi_frame": index}
        for frame in range(start, end)
    ]


def _reach_events() -> list[dict]:
    events: list[dict] = []
    events += _hold("hero", "door_open", 0, 60, 67)
    events += _hold("hero", "door_open", 1, 67, 74)
    events += _hold("hero", "door_open", 2, 74, 82)
    events += _hold("hero", "door_open", 3, 82, 94)
    events += _hold("hero", "door_open", 4, 94, APOC_ENTER)
    # Library states map through suv_hi_meta onto ajar_1 / ajar_2 / open (~18° / 42° / 68°).
    events.append({"frame": 94, "op": "prop_state", "prop": "suv", "state": "occupied"})
    events.append({"frame": 102, "op": "prop_state", "prop": "suv", "state": "headlights_on"})
    events.append({"frame": 112, "op": "prop_state", "prop": "suv", "state": "door_open"})
    events.sort(key=lambda item: (item["frame"], 0 if item["op"] == "prop_state" else 1))
    return events


def _apoc_hi() -> dict:
    return {
        "hi_bg_path": BG.as_posix(),
        "hi_bg_skip_occluders": True,
        "hi_prop_dir": SUV.as_posix(),
        "hi_prop_overrides": {"offroad_suv_side": (SUV / "suv_hi_meta.json").as_posix()},
        "hi_character_dir": ACTOR.as_posix(),
    }


def _shot(sid: str, start: int, end: int, scene: str, camera: dict, actors: list, props: list, events: list, **extra) -> dict:
    shot = {
        "id": sid,
        "scene_id": scene,
        "start_frame": start,
        "end_frame": end,
        "scene_state": {},
        "camera": camera,
        "actors": actors,
        "props": props,
        "events": events,
    }
    shot.update(extra)
    return shot


def _hero(tracks: list[dict]) -> dict:
    return {"id": "hero", "tracks": tracks}


def build_probe(path: Path) -> dict:
    stage = _base(1)
    stage.update(_apoc_hi())
    stage["cast"] = {"hero": {"char_id": "apoc_survivor"}}
    stage["shots"] = [_shot(
        "S01", 0, 1, "desert_grand_highway", _drive_camera(), [], [], [],
        drive_fpv=_fpv(0, behind_m=16, speed=10),
    )]
    _save(path, stage)
    return stage


def build_still_a(path: Path, geo: dict) -> dict:
    manifest = _load(ACTOR / "actor_frames.json")
    turn = next(i for i, item in enumerate(manifest["actions"]["head_turn"]["frames"]) if item["file"].endswith("turn_02.png"))
    stage = _base(1)
    stage.update(_apoc_hi())
    stage["cast"] = {"hero": {"char_id": "apoc_survivor"}}
    stage["props"] = {"suv": {"prop_id": "offroad_suv_side"}}
    stage["shots"] = [_shot(
        "S01", 0, 1, "apoc_highway_outpost", _camera(CAM_X),
        [_hero([_track(0, 1, "look_around", geo["stand_x"], geo["stand_x"])])],
        [{"id": "suv", "at": [VEH_X, GROUND], "state": "default"}],
        [{"frame": 0, "op": "hi_action", "actor": "hero", "hi_action": "head_turn", "hi_frame": turn}],
    )]
    _save(path, stage)
    return stage


def _steer_shots(origin: int) -> list[dict]:
    gears = [0, -6, -12, 0, 6, 12, 0]
    span = APOC_DRIVE // len(gears)
    extra = APOC_DRIVE - span * len(gears)
    shots = []
    cursor = origin
    for index, steer in enumerate(gears):
        length = span + (1 if index < extra else 0)
        shots.append(_shot(
            f"D{index + 1:02d}", cursor, cursor + length, "desert_grand_highway", _drive_camera(),
            [], [], [], drive_fpv=_fpv(steer, speed=14),
        ))
        cursor += length
    return shots


def build_apoc(path: Path, geo: dict) -> dict:
    stand = geo["stand_x"]
    start = geo["start_x"]
    mid = geo["mid_x"]
    exit_at = APOC_ENTER + APOC_DRIVE
    walk_end = exit_at + 30
    expected = 5 * 10 * (30 / FPS)
    step = int(round(expected))
    if abs(step - expected) > expected * 0.25:
        raise RuntimeError(f"exit stride {step} vs {expected}")
    left = stand - step
    stage = _base(APOC_TOTAL)
    stage.update(_apoc_hi())
    stage["cast"] = {"hero": {"char_id": "apoc_survivor"}}
    stage["props"] = {"suv": {"prop_id": "offroad_suv_side"}}
    enter = _shot(
        "S01", 0, APOC_ENTER, "apoc_highway_outpost", _camera(CAM_X),
        [_hero([
            _track(0, 30, "walk", start, mid),
            _track(30, 42, "walk", mid, stand),
            _track(42, 60, "look_around", stand, stand),
            _track(60, 94, "door_open", stand, stand),
            _track(94, APOC_ENTER, "door_open", stand, stand),
        ])],
        [{"id": "suv", "at": [VEH_X, GROUND], "state": "default"}],
        _reach_events(),
    )
    leave = _shot(
        "S09", exit_at, APOC_TOTAL, "apoc_highway_outpost", _camera(CAM_X),
        [_hero([
            _track(exit_at, walk_end, "walk", stand, left, facing=-1),
            _track(walk_end, APOC_TOTAL, "idle", left, left, facing=-1),
        ])],
        [{"id": "suv", "at": [VEH_X, GROUND], "state": "door_open"}],
        _hold("hero", "walk", 1, walk_end, APOC_TOTAL),
    )
    stage["shots"] = [enter, *_steer_shots(APOC_ENTER), leave]
    _save(path, stage)
    return stage


def _pair(hero_tracks, raider_tracks) -> list[dict]:
    return [
        {"id": "hero", "tracks": hero_tracks},
        {"id": "raider", "tracks": raider_tracks},
    ]


def build_ming(path: Path, effects: bool) -> dict:
    stage = _base(MING_TOTAL)
    stage["hi_bg_path"] = WALL.as_posix()
    stage["hi_bg_skip_occluders"] = True
    stage["hi_character_map"] = {
        "ming_soldier": MING.as_posix(),
        "qing_bannerman": MING.as_posix(),
    }
    stage["cast"] = {
        "hero": {"char_id": "ming_soldier"},
        "raider": {"char_id": "qing_bannerman"},
    }
    cam = _camera(36, CAM_Y, portrait_x=80)
    scene = "ming_city_wall_rain"
    establish = _shot(
        "S01", 0, 60, scene, cam,
        _pair(
            [_track(0, 60, "alert_idle", 128, 128)],
            [_track(0, 60, "aim", 268, 268)],
        ),
        [], [],
    )
    clash_events = []
    clash_events += _hold("hero", "slash", 0, 60, 72)
    clash_events += _hold("hero", "slash", 1, 72, 88)
    clash_events += _hold("hero", "slash", 2, 88, 108)
    clash_events += _hold("raider", "hit", 0, 60, 108)
    if effects:
        clash_events += [
            {"frame": 88, "op": "effect", "kind": "parry_sparks", "frames": 10, "actor": "hero", "facing": 1, "rect": [188, 188, 40, 32]},
            {"frame": 88, "op": "effect", "kind": "hit_flash", "frames": 4, "actor": "raider"},
            {"frame": 88, "op": "effect", "kind": "screen_shake", "frames": 8},
        ]
    clash_events.sort(key=lambda item: (item["frame"], 0 if item["op"] == "effect" else 1))
    clash = _shot(
        "S02", 60, 108, scene, cam,
        _pair(
            [_track(60, 108, "slash", 128, 158)],
            [_track(60, 108, "hit", 268, 286)],
        ),
        [], clash_events,
    )
    close = _shot(
        "S03", 108, 156, scene, cam, [], [], [],
        closeup_plate="ming_saber_grip",
    )
    recover = _shot(
        "S04", 156, 216, scene, cam,
        _pair(
            [_track(156, 216, "idle", 158, 158)],
            [_track(156, 216, "react", 286, 318)],
        ),
        [],
        sorted(
            _hold("hero", "slash", 3, 156, 216) + _hold("raider", "hit", 1, 156, 216),
            key=lambda item: (item["frame"], 0 if item["actor"] == "hero" else 1),
        ),
    )
    stage["shots"] = [establish, clash, close, recover]
    _save(path, stage)
    return stage


def build_chase(path: Path) -> dict:
    stage = _base(CHASE_TOTAL)
    stage.update(_apoc_hi())
    stage["cast"] = {"hero": {"char_id": "apoc_survivor"}}
    mirror = _shot(
        "S01", 0, 84, "desert_grand_highway", _drive_camera(), [], [], [],
        drive_fpv=_fpv(0, speed=20, chase={"behind_keyframes": [[0, 58], [83, 9]]}),
    )
    exterior = _shot(
        "S02", 84, 168, "desert_grand_highway", _drive_camera(), [], [], [],
        hi_chase=True,
        drive_fpv={"mode": "suv_chase", "chase_exterior": True, "hi_chase": True, "vehicle_id": "offroad_suv", "speed": 18},
    )
    look = _shot(
        "S03", 168, 192, "desert_grand_highway", _drive_camera(), [], [], [],
        drive_fpv=_fpv(6, speed=16, head_pitch_deg=-8, behind_m=8),
    )
    ahead = _shot(
        "S04", 192, 216, "desert_grand_highway", _drive_camera(), [], [], [],
        drive_fpv=_fpv(6, speed=12, head_pitch_deg=0, behind_m=8),
    )
    brake = _shot(
        "S05", 216, 240, "desert_grand_highway", _drive_camera(), [], [], [],
        drive_fpv=_fpv(0, speed=7, brake_pitch=6, behind_m=7),
    )
    stage["shots"] = [mirror, exterior, look, ahead, brake]
    _save(path, stage)
    return stage


def render_stage(stage_path: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    # The player resolves library/ relative to the stage file. Keep that file
    # beside library/ for the duration of the Godot run.
    runtime = ROOT / "_stage7_m2_runtime.json"
    runtime.write_text(stage_path.read_text(encoding="utf-8"), encoding="utf-8")
    command = [
        sys.executable, str(ROOT / "render_pixel_story.py"),
        str(runtime), str(output),
        "--aspect", "landscape", "--render-mode", "realism",
    ]
    try:
        subprocess.run(command, cwd=ROOT, check=True)
    finally:
        if runtime.is_file():
            runtime.unlink()
    sidecar = output.with_suffix(".zh.srt")
    if sidecar.is_file() and sidecar.stat().st_size == 0:
        sidecar.unlink()


def extract_frame(video: Path, seconds: float, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{seconds:.3f}", "-i", str(video),
        "-frames:v", "1", str(dest),
    ], check=True)


def probe_video(video: Path) -> dict:
    command = [
        str(FFMPEG).replace("ffmpeg.exe", "ffprobe.exe") if False else str(FFMPEG.parent / "ffprobe.exe"),
    ]
    # The compositor package ships ffmpeg; ffprobe sits beside it when present.
    ffprobe = FFMPEG.with_name("ffprobe.exe")
    if not ffprobe.is_file():
        ffprobe = FFMPEG
        command = [str(FFMPEG), "-hide_banner", "-i", str(video)]
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return {"file": video.name, "raw": (done.stderr or done.stdout)[-800:]}
    done = subprocess.run([
        str(ffprobe), "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,nb_frames:format=duration",
        "-of", "json", str(video),
    ], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    data = json.loads(done.stdout)
    video_streams = [item for item in data.get("streams", []) if item.get("codec_type") == "video"]
    subtitle_streams = [item for item in data.get("streams", []) if item.get("codec_type") == "subtitle"]
    head = video_streams[0] if video_streams else {}
    return {
        "file": video.name,
        "codec": head.get("codec_name"),
        "width": head.get("width"),
        "height": head.get("height"),
        "fps": head.get("avg_frame_rate") or head.get("r_frame_rate"),
        "frames": head.get("nb_frames"),
        "duration": data.get("format", {}).get("duration"),
        "subtitles": len(subtitle_streams),
    }


def paint_overlay(clean: Path, dest: Path, geo: dict) -> None:
    image = Image.open(clean).convert("RGBA")
    draw = ImageDraw.Draw(image)
    origin_x = CAM_X * SCALE
    origin_y = CAM_Y * SCALE
    ground = geo["ground_canvas"] - origin_y
    draw.line([(0, ground), (image.width, ground)], fill=(255, 214, 64, 255), width=2)
    hx, hy = geo["handle_canvas"]
    hx -= origin_x
    hy -= origin_y
    draw.ellipse((hx - 10, hy - 10, hx + 10, hy + 10), outline=(255, 64, 96, 255), width=3)
    draw.line([(hx - 16, hy), (hx + 16, hy)], fill=(255, 64, 96, 255), width=2)
    draw.line([(hx, hy - 16), (hx, hy + 16)], fill=(255, 64, 96, 255), width=2)
    font = _font(22)
    draw.text((hx + 14, hy - 28), "门把", font=font, fill=(255, 220, 220, 255))
    draw.text((16, ground - 28), "地面", font=font, fill=(255, 230, 120, 255))
    # 1 m = 171.4 canvas px on this plate. Ticks sit on the left of the frame.
    meter = 171.4
    x = 36
    top = max(8, ground - int(meter * 2))
    draw.line([(x, top), (x, ground)], fill=(120, 220, 255, 255), width=3)
    for step in range(0, 3):
        y = ground - int(round(meter * step))
        draw.line([(x - 8, y), (x + 14, y)], fill=(120, 220, 255, 255), width=2)
        draw.text((x + 18, y - 14), f"{step} m", font=font, fill=(190, 235, 255, 255))
    image.convert("RGB").save(dest)


def _cell(src: Path, label: str, size: tuple[int, int]) -> Image.Image:
    frame = Image.open(src).convert("RGB")
    frame = frame.resize(size, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, size[0], 28), fill=(0, 0, 0))
    draw.text((8, 4), label, font=_font(18), fill=(255, 255, 255))
    return frame


def build_sheets(frames: dict[str, list[tuple[str, Path]]]) -> None:
    cell = (480, 270)
    rows = []
    for name in ("apoc_enter_drive", "ming_clash", "ming_clash_nofx", "chase_discover"):
        row = Image.new("RGB", (cell[0] * 4, cell[1]), (12, 12, 12))
        for index, (label, path) in enumerate(frames[name]):
            row.paste(_cell(path, label, cell), (index * cell[0], 0))
        rows.append(row)
    sheet = Image.new("RGB", (cell[0] * 4, cell[1] * len(rows)), (0, 0, 0))
    for index, row in enumerate(rows):
        sheet.paste(row, (0, index * cell[1]))
    sheet.save(CLIPS / "m2_clips_keyframes.png")
    trip_w, trip_h = (640, 360)
    trip = Image.new("RGB", (trip_w * 3, trip_h), (0, 0, 0))
    for index, (label, path) in enumerate(frames["chase_triptych"]):
        trip.paste(_cell(path, label, (trip_w, trip_h)), (index * trip_w, 0))
    trip.save(CLIPS / "chase_triptych.png")


def _grab(video: Path, seconds: list[float], prefix: str) -> list[tuple[str, Path]]:
    grabbed = []
    folder = CLIPS / "_frames"
    for seconds_value in seconds:
        dest = folder / f"{prefix}_{seconds_value:.2f}.png"
        extract_frame(video, seconds_value, dest)
        grabbed.append((f"{prefix} {seconds_value:.1f}s", dest))
    return grabbed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", default="all", choices=("all", "probe", "stills", "clips", "sheets"))
    args = parser.parse_args()
    geo = grip_geometry()
    print("grip", {key: geo[key] for key in ("stand_x", "err_x", "err_y", "handle_canvas", "hand_canvas")})
    stages = CLIPS / "_stages"
    probe_stage = stages / "probe.json"
    still_stage = stages / "still_a.json"
    apoc_stage = stages / "apoc.json"
    ming_stage = stages / "ming.json"
    nofx_stage = stages / "ming_nofx.json"
    chase_stage = stages / "chase.json"
    for builder, target in (
        (lambda: build_probe(probe_stage), probe_stage),
        (lambda: build_still_a(still_stage, geo), still_stage),
        (lambda: build_apoc(apoc_stage, geo), apoc_stage),
        (lambda: build_ming(ming_stage, True), ming_stage),
        (lambda: build_ming(nofx_stage, False), nofx_stage),
        (lambda: build_chase(chase_stage), chase_stage),
    ):
        stage = builder()
        validate_stage_v2(stage, ROOT)
        print("validated", target.name, "frames", stage["total_frames"], "shots", len(stage["shots"]))

    phase = args.phase
    if phase in {"all", "probe", "stills"}:
        render_stage(probe_stage, CLIPS / "_work" / "probe.mp4")
        extract_frame(CLIPS / "_work" / "probe.mp4", 0, PROBE)
        STILLS.mkdir(parents=True, exist_ok=True)
        extract_frame(CLIPS / "_work" / "probe.mp4", 0, STILLS / "still_B_clean.png")
        print("probe", PROBE)
    if phase in {"all", "stills"}:
        render_stage(still_stage, CLIPS / "_work" / "still_a.mp4")
        extract_frame(CLIPS / "_work" / "still_a.mp4", 0, STILLS / "still_A_clean.png")
        paint_overlay(STILLS / "still_A_clean.png", STILLS / "still_A_overlay.png", geo)
        print("stills", STILLS)
    videos = {
        "apoc_enter_drive": apoc_stage,
        "ming_clash": ming_stage,
        "ming_clash_nofx": nofx_stage,
        "chase_discover": chase_stage,
    }
    if phase in {"all", "clips"}:
        for name, stage_path in videos.items():
            render_stage(stage_path, CLIPS / f"{name}.mp4")
            print("clip", name, probe_video(CLIPS / f"{name}.mp4"))
    if phase in {"all", "sheets", "clips"}:
        times = {
            "apoc_enter_drive": [1.2, 3.7, 7.0, 12.4],
            "ming_clash": [1.0, 3.75, 5.5, 8.0],
            "ming_clash_nofx": [1.0, 3.75, 5.5, 8.0],
            "chase_discover": [3.1, 5.6, 7.6, 9.4],
        }
        frames = {name: _grab(CLIPS / f"{name}.mp4", stamps, name) for name, stamps in times.items()}
        frames["chase_triptych"] = _grab(CLIPS / "chase_discover.mp4", [3.2, 5.8, 9.2], "triptych")
        build_sheets(frames)
        for name in videos:
            print(json.dumps(probe_video(CLIPS / f"{name}.mp4"), ensure_ascii=False))


if __name__ == "__main__":
    main()
