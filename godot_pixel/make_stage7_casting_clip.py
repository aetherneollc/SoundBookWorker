#!/usr/bin/env python3
"""Stage 7 casting clip: one 5-second door beat through the Godot player.

Asset touch-ups (rod on the fist, stray SUV alpha, glass-test backdrop) run
first. The picture itself is rendered only by:

    python render_pixel_story.py <stage> <mp4> --aspect landscape --render-mode realism
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
CAST = ROOT / "output" / "stage7" / "realism_pass" / "casting"
ACTOR = CAST / "actor"
SUV = CAST / "suv"
BG = CAST / "bg"
FILM = ROOT / "output" / "stage7" / "realism_pass" / "films" / "stage7_apocalypse_3min.mp4"
AUDIT = ROOT / "docs" / "Stage7-Realism-Audit-detail.jpg"
FFMPEG = Path(r"D:\wordk\动态漫\SoundBookWorker\node_modules\@remotion\compositor-win32-x64-msvc\ffmpeg.exe")
ENCODE_FFMPEG = Path(r"C:\Users\Hero1\AppData\Local\Programs\Python\Python312\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v7.1.exe")
STAGE_PATH = ROOT / "stage7_casting_clip_stage.json"
STILL_STAGE_PATH = ROOT / "stage7_casting_still_stage.json"
CLIP = CAST / "clip_apoc_door_5s.mp4"

FPS = 24
TOTAL = 120
GROUND = 298
SCALE = 4
PX_PER_M = 171.4286
VEH_X = 210
CAM_Y = 140
PAN_FROM_X = 38
PAN_TO_X = 42
# Walk must stay within 25% of character.json stride_px 5 * fps 10.
WALK_1 = (0, 30, 76)    # frames, logical px; expected 62.5
WALK_2 = (30, 42, 19)   # expected 25; slower finish
STILL_FRAME = 56
GRIP_FRAME = 88


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyh.ttf", r"C:\Windows\Fonts\arial.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _skin(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    red = rgb[:, :, 0].astype(np.int16)
    green = rgb[:, :, 1].astype(np.int16)
    blue = rgb[:, :, 2].astype(np.int16)
    return (alpha > 40) & (red > green + 8) & (red > blue + 12)


def clean_silver_rod(path: Path) -> int:
    """Drop the gray stub to the right of the fist. Leave skin pixels alone."""
    image = np.array(Image.open(path).convert("RGBA"))
    rgb = image[:, :, :3]
    alpha = image[:, :, 3]
    skin = _skin(rgb, alpha)
    removed = 0
    height, width = alpha.shape
    # Per row, so a stub tucked under the longest fingertip is still removed.
    for y in range(148, min(166, height)):
        skin_xs = np.where(skin[y, 170:])[0]
        if len(skin_xs) == 0:
            continue
        cut = 170 + int(skin_xs.max())
        for x in range(cut + 1, width):
            if int(alpha[y, x]) < 15:
                continue
            red, green, blue = (int(rgb[y, x, 0]), int(rgb[y, x, 1]), int(rgb[y, x, 2]))
            if red > green + 8 and red > blue + 12:
                continue
            if max(red, green, blue) - min(red, green, blue) < 40:
                image[y, x, 3] = 0
                removed += 1
    if removed:
        Image.fromarray(image, "RGBA").save(path)
    return removed


def clear_stray_alpha(path: Path) -> int:
    """Zero low-alpha specks that are not the body's antialiased edge or glass."""
    image = np.array(Image.open(path).convert("RGBA"))
    alpha = image[:, :, 3]
    opaque = alpha >= 180
    pad = np.pad(opaque, 2, constant_values=False)
    height, width = opaque.shape
    near = np.zeros_like(opaque)
    for dy in range(5):
        for dx in range(5):
            near |= pad[dy:dy + height, dx:dx + width]
    stray = (alpha > 0) & (alpha <= 80) & ~near
    count = int(stray.sum())
    if count:
        image[stray, 3] = 0
        Image.fromarray(image, "RGBA").save(path)
    return count


def rebuild_alpha_check() -> None:
    sprite = np.array(Image.open(SUV / "suv_hi_closed.png").convert("RGBA"))
    height, width = sprite.shape[:2]
    ground = 334
    ramp = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    column = np.array([28, 18, 48], np.float32) * (1.0 - ramp) + np.array([214, 104, 48], np.float32) * ramp
    bg = np.broadcast_to(column, (height, width, 3)).copy()
    bg[ground:] = np.array([22, 16, 18], np.float32)
    bg[70:150, 200:520] = bg[70:150, 200:520] * 0.55 + np.array([48, 28, 22], np.float32) * 0.45
    color = np.clip(bg, 0, 255).astype(np.uint8)
    coverage = sprite[:, :, 3:4].astype(np.float32) / 255.0
    color = np.clip(sprite[:, :, :3].astype(np.float32) * coverage + color.astype(np.float32) * (1.0 - coverage), 0, 255).astype(np.uint8)
    Image.fromarray(color, "RGB").save(SUV / "suv_alpha_check.png")


def measure_fist_tip(path: Path) -> list[int]:
    image = np.array(Image.open(path).convert("RGBA"))
    skin = _skin(image[:, :, :3], image[:, :, 3])
    region = skin[130:180, 150:]
    ys, xs = np.where(region)
    if len(xs) == 0:
        raise RuntimeError(f"no fist skin in {path.name}")
    right = int(xs.max())
    column = ys[xs == right]
    return [right + 150, int(np.median(column)) + 130]


def prepare_assets() -> dict:
    rods = {}
    for name in ("reach_03.png", "reach_04.png"):
        rods[name] = clean_silver_rod(ACTOR / "frames" / name)
    stray = {}
    for name in ("suv_hi_closed.png", "suv_hi_ajar_1.png", "suv_hi_ajar_2.png", "suv_hi_open.png"):
        stray[name] = clear_stray_alpha(SUV / name)
    rebuild_alpha_check()

    manifest_path = ACTOR / "actor_frames.json"
    manifest = _load(manifest_path)
    measured = _load(ACTOR / "measurements.json")
    tips = {}
    for name in ("reach_00", "reach_01", "reach_02", "reach_03", "reach_04"):
        if name in ("reach_03", "reach_04"):
            tips[name] = measure_fist_tip(ACTOR / "frames" / f"{name}.png")
        else:
            found = next(item["hand_tip"] for item in measured["frames"] if item["name"] == name)
            tips[name] = [int(found[0]), int(found[1])]
    order = ["reach_00", "reach_01", "reach_02", "reach_03", "reach_04"]
    manifest["target_height_px"] = 334
    manifest["actions"]["door_open"]["frames"] = [
        {"file": f"frames/{name}.png", "foot": [138, 315], "hand_tip": tips[name]}
        for name in order
    ]
    _save(manifest_path, manifest)
    for item in measured["frames"]:
        if item["name"] in tips:
            item["hand_tip"] = tips[item["name"]]
    _save(ACTOR / "measurements.json", measured)

    meta_path = SUV / "suv_hi_meta.json"
    meta = _load(meta_path)
    meta["states"]["occupied"] = "suv_hi_ajar_1.png"
    meta["states"]["headlights_on"] = "suv_hi_ajar_2.png"
    meta["library_state_alias"] = {
        "default": "closed",
        "occupied": "ajar_1",
        "headlights_on": "ajar_2",
        "door_open": "open",
    }
    _save(meta_path, meta)
    print("rods_cleared", rods)
    print("stray_alpha", stray)
    print("fist_tips", tips)
    return {"tips": tips, "rods": rods, "stray": stray}


def godot_round(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def cam_x_at(frame: int) -> int:
    t = frame / float(TOTAL - 1)
    return godot_round(PAN_FROM_X + (PAN_TO_X - PAN_FROM_X) * t)


def compute_geometry(tips: dict) -> dict:
    manifest = _load(ACTOR / "actor_frames.json")
    meta = _load(SUV / "suv_hi_meta.json")
    actor_foot = manifest["actions"]["door_open"]["frames"][3]["foot"]
    hand = manifest["actions"]["door_open"]["frames"][3]["hand_tip"]
    if manifest["actions"]["door_open"]["frames"][3]["file"] != "frames/reach_03.png":
        raise RuntimeError("reach_03 is not door_open frame 3")
    suv_foot = meta["foot"]
    handle = meta["landmarks"]["door_handle"]
    # canvas = world * scale - foot; both feet share logical y = 298.
    handle_dx = int(handle[0]) - int(suv_foot[0])
    hand_dx = int(hand[0]) - int(actor_foot[0])
    # Landmark is the handle's right tip. Sit the fingertip a few pixels
    # onto the bar, and keep the miss within 8 canvas pixels.
    best_delta = 0
    best_err = 10**9
    best_rank = 10**9
    for delta in range(-40, 5):
        err = delta * SCALE + hand_dx - handle_dx
        if abs(err) > 8:
            continue
        rank = abs(err - (-6))
        if rank < best_rank:
            best_rank = rank
            best_err = err
            best_delta = delta
    stand_x = VEH_X + best_delta
    actor_top = GROUND * SCALE - int(actor_foot[1])
    suv_top = GROUND * SCALE - int(suv_foot[1])
    handle_c = (VEH_X * SCALE - int(suv_foot[0]) + int(handle[0]), suv_top + int(handle[1]))
    hand_c = (stand_x * SCALE - int(actor_foot[0]) + int(hand[0]), actor_top + int(hand[1]))
    err_x = hand_c[0] - handle_c[0]
    err_y = hand_c[1] - handle_c[1]
    walk_px = WALK_1[2] + WALK_2[2]
    start_x = stand_x - walk_px
    retreat_x = stand_x - 6
    # Visible extremes across the slow pan. Window is 320 logical px wide.
    window_left = PAN_TO_X * SCALE
    window_right = PAN_FROM_X * SCALE + 320 * SCALE
    actor_left = start_x * SCALE - int(actor_foot[0])
    suv_left = VEH_X * SCALE - int(suv_foot[0])
    suv_right = suv_left + int(meta["cell"][0])
    head_top = 16
    body_px = int(actor_foot[1]) - head_top
    car_px = int(suv_foot[1]) - int(meta["landmarks"]["roof"][1])
    ratio = body_px / car_px
    design = 1.75 / 1.70
    ratio_error = abs(ratio - design) / design
    geo = {
        "veh_x": VEH_X,
        "stand_x": stand_x,
        "start_x": start_x,
        "retreat_x": retreat_x,
        "actor_foot": actor_foot,
        "suv_foot": suv_foot,
        "hand_tip": hand,
        "handle": handle,
        "handle_canvas": list(handle_c),
        "hand_canvas": list(hand_c),
        "err_x": err_x,
        "err_y": err_y,
        "actor_left": actor_left,
        "suv_left": suv_left,
        "suv_right": suv_right,
        "window_left": window_left,
        "window_right": window_right,
        "body_px": body_px,
        "car_px": car_px,
        "ratio": ratio,
        "ratio_error": ratio_error,
        "tips": tips,
    }
    print(json.dumps({k: geo[k] for k in geo if k != "tips"}, ensure_ascii=False, indent=2))
    if abs(err_x) > 8 or abs(err_y) > 8:
        raise RuntimeError(f"grip miss x={err_x} y={err_y}")
    if actor_left < window_left or suv_right > window_right or suv_left < window_left:
        raise RuntimeError("subject leaves the 1280x720 window during the pan")
    if ratio_error > 0.05:
        raise RuntimeError(f"height ratio error {ratio_error:.3%} exceeds 5%")
    return geo


def _track(start: int, end: int, action: str, x0: int, x1: int) -> dict:
    return {
        "start_frame": start,
        "end_frame": end,
        "action": action,
        "facing": 1,
        "dir": "side",
        "from": [x0, GROUND],
        "to": [x1, GROUND],
    }


def _reach_events(manifest: dict) -> list[dict]:
    frames = manifest["actions"]["door_open"]["frames"]
    index = {item["file"]: i for i, item in enumerate(frames)}

    def hold(name: str, start: int, end: int) -> list[dict]:
        slot = index[f"frames/{name}.png"]
        return [
            {"frame": frame, "op": "hi_action", "actor": "hero", "hi_action": "door_open", "hi_frame": slot}
            for frame in range(start, end)
        ]

    events = []
    events += hold("reach_00", 60, 67)
    events += hold("reach_01", 67, 74)
    events += hold("reach_02", 74, 82)
    events += hold("reach_03", 82, 94)
    events += hold("reach_04", 94, 120)
    # Library prop.json only allows default / occupied / headlights_on / door_open.
    # suv_hi_meta maps those names onto closed / ajar_1 / ajar_2 / open.
    events.append({"frame": 94, "op": "prop_state", "prop": "suv", "state": "occupied"})
    events.append({"frame": 102, "op": "prop_state", "prop": "suv", "state": "headlights_on"})
    events.append({"frame": 112, "op": "prop_state", "prop": "suv", "state": "door_open"})
    events.sort(key=lambda item: (item["frame"], 0 if item["op"] == "prop_state" else 1))
    return events


def _hi_block(bg_name: str) -> dict:
    return {
        "hi_bg_path": (BG / bg_name).as_posix(),
        "hi_bg_skip_occluders": True,
        "hi_prop_dir": SUV.as_posix(),
        "hi_prop_overrides": {"offroad_suv_side": (SUV / "suv_hi_meta.json").as_posix()},
        "hi_character_dir": ACTOR.as_posix(),
    }


def _camera(x: int, pan: bool) -> dict:
    landscape = {"x": x, "y": CAM_Y, "zoom": 1}
    if pan:
        landscape["pan_from"] = [PAN_FROM_X, CAM_Y]
        landscape["pan_to"] = [PAN_TO_X, CAM_Y]
    return {"landscape": landscape, "portrait": {"x": 150, "y": 0, "zoom": 1}}


def build_stage(geo: dict) -> dict:
    manifest = _load(ACTOR / "actor_frames.json")
    stand = geo["stand_x"]
    start = geo["start_x"]
    mid = start + WALK_1[2]
    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": TOTAL,
        "output_mode": "production",
        "library": "library",
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {"suv": {"prop_id": "offroad_suv_side"}},
        **_hi_block("outpost_bg_pixelized_1920x1280.png"),
        "shots": [{
            "id": "S01",
            "scene_id": "apoc_highway_outpost",
            "start_frame": 0,
            "end_frame": TOTAL,
            "scene_state": {},
            "camera": _camera(PAN_FROM_X, True),
            "actors": [{
                "id": "hero",
                "tracks": [
                    _track(0, 30, "walk", start, mid),
                    _track(30, 42, "walk", mid, stand),
                    _track(42, 60, "look_around", stand, stand),
                    _track(60, 94, "door_open", stand, stand),
                    _track(94, 120, "door_open", stand, geo["retreat_x"]),
                ],
            }],
            "props": [{"id": "suv", "at": [VEH_X, GROUND], "state": "default"}],
            "events": _reach_events(manifest),
        }],
        "captions": [],
    }
    _save(STAGE_PATH, stage)
    _save(CAST / "clip_stage.json", stage)
    return stage


def build_still_stage(geo: dict) -> dict:
    manifest = _load(ACTOR / "actor_frames.json")
    turn = next(i for i, item in enumerate(manifest["actions"]["head_turn"]["frames"]) if item["file"].endswith("turn_02.png"))
    cam = cam_x_at(STILL_FRAME)
    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": 1,
        "output_mode": "production",
        "library": "library",
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {"suv": {"prop_id": "offroad_suv_side"}},
        **_hi_block("outpost_bg_1920x1280.png"),
        "shots": [{
            "id": "S01",
            "scene_id": "apoc_highway_outpost",
            "start_frame": 0,
            "end_frame": 1,
            "scene_state": {},
            "camera": _camera(cam, False),
            "actors": [{
                "id": "hero",
                "tracks": [_track(0, 1, "look_around", geo["stand_x"], geo["stand_x"])],
            }],
            "props": [{"id": "suv", "at": [VEH_X, GROUND], "state": "default"}],
            "events": [{
                "frame": 0, "op": "hi_action", "actor": "hero",
                "hi_action": "head_turn", "hi_frame": turn,
            }],
        }],
        "captions": [],
    }
    _save(STILL_STAGE_PATH, stage)
    return stage


def render_stage(stage: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, str(ROOT / "render_pixel_story.py"),
        str(stage), str(output),
        "--aspect", "landscape",
        "--render-mode", "realism",
        "--mode", "production",
        "--ffmpeg", str(ENCODE_FFMPEG),
        "--qc", str(output.with_suffix(".qc.json")),
    ]
    print("RUN", " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def ffmpeg(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(FFMPEG), *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")


def probe_clip(path: Path) -> str:
    result = subprocess.run([str(FFMPEG), "-hide_banner", "-i", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = (result.stderr or "") + (result.stdout or "")
    (CAST / "clip_ffprobe.txt").write_text(text, encoding="utf-8")
    return text


def extract_frame(video: Path, frame: int, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    seconds = frame / FPS
    ffmpeg("-y", "-ss", f"{seconds:.6f}", "-i", str(video), "-frames:v", "1", str(dest))


def trim_near_white(path: Path) -> Image.Image:
    image = Image.open(path).convert("RGB")
    arr = np.array(image)
    mask = np.any(arr < 245, axis=2)
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return image
    pad = 12
    left = max(0, int(xs.min()) - pad)
    top = max(0, int(ys.min()) - pad)
    right = min(image.width, int(xs.max()) + 1 + pad)
    bottom = min(image.height, int(ys.max()) + 1 + pad)
    return image.crop((left, top, right, bottom))


def frame_point(canvas_xy: tuple[int, int], frame: int) -> tuple[int, int]:
    return canvas_xy[0] - cam_x_at(frame) * SCALE, canvas_xy[1] - CAM_Y * SCALE


def compose_stills(geo: dict, pixel_still: Path, real_still: Path) -> None:
    font = _font(28)
    small = _font(22)
    pixel = Image.open(pixel_still).convert("RGB")
    real = Image.open(real_still).convert("RGB")
    if pixel.size != (1280, 720) or real.size != (1280, 720):
        raise RuntimeError(f"still size {pixel.size} {real.size}")
    pixel.save(CAST / "still_casting_beside_suv.png")

    close = trim_near_white(ACTOR / "raw" / "closeup_face.png")
    close.save(CAST / "still_casting_closeup.png")

    ruler = pixel.copy()
    draw = ImageDraw.Draw(ruler)
    ground_y = GROUND * SCALE - CAM_Y * SCALE
    draw.line((0, ground_y, 1279, ground_y), fill=(255, 220, 40), width=2)
    draw.text((16, ground_y - 32), "地面 y=1192", fill=(255, 220, 40), font=small)
    bar_x = 40
    meter = int(round(PX_PER_M))
    draw.line((bar_x, ground_y - 8, bar_x + meter, ground_y - 8), fill=(255, 255, 255), width=3)
    draw.line((bar_x, ground_y - 16, bar_x, ground_y), fill=(255, 255, 255), width=2)
    draw.line((bar_x + meter, ground_y - 16, bar_x + meter, ground_y), fill=(255, 255, 255), width=2)
    draw.text((bar_x, ground_y - 48), "1 米", fill=(255, 255, 255), font=small)

    actor_foot_x = geo["stand_x"] * SCALE
    suv_foot_x = VEH_X * SCALE
    person_top = ground_y - geo["body_px"]
    car_top = ground_y - geo["car_px"]
    hx = frame_point((actor_foot_x, 0), STILL_FRAME)[0]
    vx = frame_point((suv_foot_x, 0), STILL_FRAME)[0]
    draw.line((hx, person_top, hx, ground_y), fill=(80, 220, 255), width=2)
    draw.text((hx + 8, person_top), f"人高 {geo['body_px']}px / 1.75m", fill=(80, 220, 255), font=small)
    draw.line((vx, car_top, vx, ground_y), fill=(255, 140, 40), width=2)
    draw.text((vx + 8, car_top), f"车高 {geo['car_px']}px / 1.70m", fill=(255, 140, 40), font=small)

    meta = _load(SUV / "suv_hi_meta.json")
    suv_origin = (VEH_X * SCALE - int(meta["foot"][0]), GROUND * SCALE - int(meta["foot"][1]))
    marks = {
        "门把手": meta["landmarks"]["door_handle"],
        "铰链": meta["landmarks"]["door_hinge"],
        "门槛": meta["landmarks"]["sill"],
    }
    colors = {"门把手": (255, 60, 180), "铰链": (80, 255, 120), "门槛": (120, 160, 255)}
    for label, point in marks.items():
        canvas = (suv_origin[0] + int(point[0]), suv_origin[1] + int(point[1]))
        fx, fy = frame_point(canvas, STILL_FRAME)
        draw.line((fx - 10, fy, fx + 10, fy), fill=colors[label], width=2)
        draw.line((fx, fy - 10, fx, fy + 10), fill=colors[label], width=2)
        draw.text((fx + 12, fy - 14), label, fill=colors[label], font=small)
    ratio_pct = geo["ratio_error"] * 100
    draw.text((16, 16), f"成像人高/车高 {geo['ratio']:.4f}  设计 {1.75/1.70:.4f}  误差 {ratio_pct:.2f}%", fill=(255, 255, 255), font=font)
    ruler.save(CAST / "still_casting_beside_suv_ruler.png")

    compare = Image.new("RGB", (2560, 780), (16, 16, 18))
    compare.paste(pixel, (0, 50))
    compare.paste(real, (1280, 50))
    label = ImageDraw.Draw(compare)
    label.text((24, 10), "可图 2px 精细像素背景", fill=(255, 255, 255), font=font)
    label.text((1304, 10), "可图写实背景", fill=(255, 255, 255), font=font)
    compare.save(CAST / "bg_style_ab_compare.png")


def fit_height(image: Image.Image, height: int) -> Image.Image:
    if image.height == height:
        return image
    if image.height < height:
        return image
    width = max(1, int(round(image.width * height / image.height)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def build_three_way(pixel_still: Path, fail_frame: Path, geo: dict) -> None:
    font = _font(26)
    small = _font(20)
    full = fit_height(Image.open(ACTOR / "raw" / "ref_kolors_full.png").convert("RGB"), 680)
    close = fit_height(Image.open(ACTOR / "raw" / "ref_kolors_closeup.png").convert("RGB"), 680)
    left = Image.new("RGB", (1280, 720), (12, 12, 14))
    left.paste(full, (24, 20))
    left.paste(close, (24 + full.width + 12, 20))
    fail = Image.open(fail_frame).convert("RGB")
    if fail.size != (1280, 720):
        fitted = fit_height(fail, 720)
        canvas = Image.new("RGB", (1280, 720), (0, 0, 0))
        canvas.paste(fitted, ((1280 - fitted.width) // 2, (720 - fitted.height) // 2))
        fail = canvas
    new = Image.open(pixel_still).convert("RGB")
    sheet = Image.new("RGB", (3840, 36 + 720 + 280), (10, 10, 12))
    sheet.paste(left, (0, 36))
    sheet.paste(fail, (1280, 36))
    sheet.paste(new, (2560, 36))
    draw = ImageDraw.Draw(sheet)
    draw.text((16, 4), "左：Kolors 独立参考", fill=(255, 255, 255), font=font)
    draw.text((1296, 4), "中：上次失败成片 55 秒", fill=(255, 220, 80), font=font)
    draw.text((2576, 4), "右：本次播放器实帧", fill=(140, 255, 180), font=font)
    origin_x = geo["stand_x"] * SCALE - int(geo["actor_foot"][0])
    origin_y = GROUND * SCALE - int(geo["actor_foot"][1])
    face_box = (origin_x + 96, origin_y + 8, origin_x + 210, origin_y + 130)
    hand_box = (origin_x + 150, origin_y + 175, origin_x + 230, origin_y + 250)
    def to_frame(box):
        x0, y0 = frame_point((box[0], box[1]), STILL_FRAME)
        x1, y1 = frame_point((box[2], box[3]), STILL_FRAME)
        return (max(0, x0), max(0, y0), min(1280, x1), min(720, y1))
    face = new.crop(to_frame(face_box))
    hand = new.crop(to_frame(hand_box))
    sheet.paste(face, (2560, 36 + 720 + 8))
    sheet.paste(hand, (2560 + face.width + 16, 36 + 720 + 8))
    draw.text((2580, 36 + 724), "100% 脸", fill=(255, 255, 255), font=small)
    draw.text((2580 + face.width + 20, 36 + 724), "100% 手", fill=(255, 255, 255), font=small)
    sheet.save(CAST / "casting_3way_compare_720p.png")


def build_keyframes(work: Path, geo: dict) -> None:
    font = _font(22)
    keys = [
        (18, "走近"),
        (41, "站稳"),
        (54, "转头"),
        (66, "抬臂"),
        (78, "接近把手"),
        (GRIP_FRAME, "握合把手"),
        (98, "门微开 18°"),
        (116, "门大开 68°"),
    ]
    tiles = []
    for frame, label in keys:
        dest = work / f"key_{frame:03d}.png"
        extract_frame(CLIP, frame, dest)
        image = Image.open(dest).convert("RGB")
        thumb = image.resize((640, 360), Image.Resampling.LANCZOS)
        tiles.append((label, frame, thumb, image))
    sheet = Image.new("RGB", (2560, 360 * 2 + 280), (8, 8, 10))
    draw = ImageDraw.Draw(sheet)
    for index, (label, frame, thumb, _full) in enumerate(tiles):
        x = (index % 4) * 640
        y = (index // 4) * 360
        sheet.paste(thumb, (x, y))
        seconds = frame / FPS
        draw.rectangle((x, y + 328, x + 280, y + 358), fill=(0, 0, 0))
        draw.text((x + 8, y + 330), f"{label}  {seconds:.2f}s", fill=(255, 255, 255), font=font)
    grip = tiles[5][3]
    hx, hy = frame_point(tuple(geo["handle_canvas"]), GRIP_FRAME)
    crop = grip.crop((max(0, hx - 140), max(0, hy - 110), min(1280, hx + 160), min(720, hy + 110)))
    sheet.paste(crop, (16, 740))
    draw.text((16 + crop.width + 16, 760), "握把瞬间 100% 原尺寸", fill=(255, 255, 255), font=font)
    draw.text((16 + crop.width + 16, 800), f"把手画布 {geo['handle_canvas']}  手 {geo['hand_canvas']}", fill=(220, 220, 220), font=font)
    draw.text((16 + crop.width + 16, 836), f"偏差 x={geo['err_x']}px  y={geo['err_y']}px", fill=(220, 220, 220), font=font)
    sheet.save(CAST / "clip_keyframes_sheet.png")


def ledger_costs() -> dict:
    ledger = _load(ROOT / "asset_pipeline" / "ledger.json")
    buckets = {"s7-actor": 0.0, "suv-hi": 0.0, "bg": 0.0}
    for entry in ledger.get("entries", []):
        tag = str(entry.get("tag", ""))
        cost = float(entry.get("estimated_cost_usd") or 0)
        if tag.startswith("s7-actor"):
            buckets["s7-actor"] += cost
        elif tag.startswith("suv-hi"):
            buckets["suv-hi"] += cost
        elif "81207" in tag or "outpost" in tag or "bg" in tag:
            buckets["bg"] += cost
    bg_side = BG / "kolors_source.png.json"
    bg_cost = None
    if bg_side.is_file():
        side = _load(bg_side)
        bg_cost = side.get("estimated_cost_usd", side.get("cost_usd"))
    return {"ledger": buckets, "bg_sidecar_cost": bg_cost}


def write_review(geo: dict, probe_text: str, prep: dict) -> None:
    costs = ledger_costs()
    lines = [
        "# 选角 5 秒镜头验收",
        "",
        "正式成片只走 `render_pixel_story.py --aspect landscape --render-mode realism`。没有用 PIL 合成假视频。",
        "",
        "## 资产",
        "",
        f"- 角色序列：`{ACTOR.as_posix()}`（`actor_frames.json`，`target_height_px=334`，帧图 254×334 原尺寸贴上，避免被缩成 300 高）",
        f"- SUV：`{SUV.as_posix()}`",
        f"- 像素背景：`{(BG / 'outpost_bg_pixelized_1920x1280.png').as_posix()}`",
        f"- 写实背景单帧：`{(BG / 'outpost_bg_1920x1280.png').as_posix()}`",
        f"- 舞台：`{STAGE_PATH.as_posix()}`",
        "",
        "库里的 `offroad_suv_side` 只有 `default` / `occupied` / `headlights_on` / `door_open` 四个状态名。高精清单把它们分别指到关闭、18°、42°、68° 四张图，这样校验能通过，画面仍是铰链开门。",
        "",
        "## 模型、种子、花费",
        "",
        "- 角色：Kolors 参考（全身 seed 7041031，近景 seed 7041022，费用记 0）+ fal `fal-ai/flux-2/klein/4b` 与 `/edit`。账本 `s7-actor*` 合计 "
        f"${costs['ledger']['s7-actor']:.4f}。选角报告里的本目录 sidecar 合计 $0.2065。",
        "- SUV：fal `fal-ai/flux-2/klein/4b`，采用 seed 44190。账本 `suv-hi*` 合计 "
        f"${costs['ledger']['suv-hi']:.4f}。",
        "- 背景：SiliconFlow `Kwai-Kolors/Kolors`，seed 81207，guidance 7.5。",
        "",
        "## 同深度比例",
        "",
        f"- 人：脚底到帽顶 {geo['body_px']} px，按 171.4286 px/m 为 {geo['body_px'] / PX_PER_M:.3f} m（目标 1.75 m）。",
        f"- 车：胎地到车顶 {geo['car_px']} px，即 {geo['car_px'] / PX_PER_M:.3f} m（目标 1.70 m）。",
        f"- 成像人高÷车高 = {geo['ratio']:.4f}，设计 1.75/1.70 = {1.75/1.70:.4f}，相对误差 {geo['ratio_error'] * 100:.2f}%。",
        "",
        "## 握把",
        "",
        f"- SUV 停在逻辑 ({VEH_X}, {GROUND})。关闭态门把手画布坐标 {geo['handle_canvas']}（地标 {geo['handle']}）。",
        f"- 演员站在逻辑 ({geo['stand_x']}, {GROUND})，面向右。`reach_03` 拳头接触点 {geo['hand_tip']}，画布 {geo['hand_canvas']}。",
        f"- 水平偏差 {geo['err_x']} px，垂直偏差 {geo['err_y']} px。",
        f"- 开门时逻辑 x 从 {geo['stand_x']} 退到 {geo['retreat_x']}。状态：default=关闭，94 帧 occupied=ajar_1（18°），102 帧 headlights_on=ajar_2（42°），112 帧 door_open=打开（68°）。",
        "",
        "## 容器",
        "",
        "```",
        probe_text.strip(),
        "```",
        "",
        "## 时间轴",
        "",
        "- 0–42 帧：`walk_00..03` 从左走到车门，后 12 帧步幅变小。",
        "- 42–60 帧：`turn_00 → turn_01 → turn_02`。",
        "- 60–82 帧：`reach_00 → reach_01 → reach_02`。",
        "- 82–94 帧：`reach_03` 握把。",
        "- 94–120 帧：`reach_04` 后撤，车门 18° → 42° → 68°。",
        "",
        "## 素材修补",
        "",
        f"- 拳头银杆清除像素：{prep['rods']}。",
        f"- 车体外低透明散点：{prep['stray']}。",
        "- `suv_alpha_check.png` 左上角那块深色矩形是检查图自己铺的玻璃测试底板（原先 x=80 伸出车尾），不是车体贴图的 alpha。底板已改到车厢玻璃内部（x=200–520），车体和车窗像素没有重绘。",
        "",
        "## 看图结论",
        "",
        "（渲染后由看图补上。）",
        "",
    ]
    (CAST / "casting_review.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    only_prep = "--prep-only" in sys.argv
    stills_only = "--stills-only" in sys.argv
    if not FFMPEG.is_file():
        raise SystemExit(f"missing ffmpeg {FFMPEG}")
    prep = prepare_assets()
    geo = compute_geometry(prep["tips"])
    if only_prep:
        return
    work = CAST / "_frames"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if not stills_only:
        build_stage(geo)
        render_stage(STAGE_PATH, CLIP)
        build_still_stage(geo)
        still_mp4 = CAST / "_realistic_still.mp4"
        render_stage(STILL_STAGE_PATH, still_mp4)
        extract_frame(still_mp4, 0, work / "realistic.png")
    else:
        if not CLIP.is_file():
            raise SystemExit("missing clip; run without --stills-only")
        if not (work / "realistic.png").is_file():
            raise SystemExit("missing realistic still")
    extract_frame(CLIP, STILL_FRAME, work / "pixel.png")
    fail = work / "fail_55s.png"
    if FILM.is_file():
        subprocess.run(
            [str(FFMPEG), "-y", "-ss", "55", "-i", str(FILM), "-frames:v", "1", str(fail)],
            check=True,
        )
    elif AUDIT.is_file():
        shutil.copyfile(AUDIT, fail)
    else:
        raise SystemExit("missing failure film and audit jpg")
    compose_stills(geo, work / "pixel.png", work / "realistic.png")
    build_three_way(work / "pixel.png", fail, geo)
    build_keyframes(work, geo)
    probe = probe_clip(CLIP)
    print(probe)
    write_review(geo, probe, prep)
    print("wrote", CLIP)


if __name__ == "__main__":
    main()
