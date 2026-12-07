#!/usr/bin/env python3
"""Stage 7 realism casting for one actor: apoc_survivor.

Photographs come only from SiliconFlow Kolors (independent reference) and
fal.ai FLUX.2 Klein (the official master and every pose). This module never
draws a person with polygons, ellipses, or strokes. Local code only removes
the studio backdrop, scales the cutout, and writes the playback contract.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers.fal_client import klein_edit, klein_t2i, read_ledger, redact  # noqa: E402
from providers.siliconflow_client import kolors  # noqa: E402

ACTOR = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "actor"
RAW = ACTOR / "raw"
REJECTS = RAW / "rejects"
FRAMES = ACTOR / "frames"
REPORT = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "actor_report.md"
MEASUREMENTS = ACTOR / "measurements.json"

TAG = "s7-actor"
TASK_BUDGET_USD = 0.45
TARGET_H = 300
PX_PER_M = 171.4286
CHAR_ID = "apoc_survivor"
MARGIN = 16
BOTTOM_PAD = 18

# Portrait plates leave room for cap, boots, and a forward reach.
FULL_SIZE = (960, 1408)
CLOSE_SIZE = (1024, 1024)
KOLORS_FULL = (720, 1440)
KOLORS_CLOSE = (1024, 1024)

MASTER_SEEDS = (7041101, 7041102, 7041103, 7041104)

NEGATIVE = (
    "cartoon, anime, pixel art, chibi, illustration, painting, sketch, 3d render, "
    "game character, doll, plastic skin, extra fingers, missing fingers, fused fingers, "
    "deformed face, cropped head, cropped feet, goggles over eyes, sunglasses, mask, "
    "helmet, text, watermark, logo, multiple people, blurry, shadow, floor, ground"
)

KOLORS_FULL_PROMPT = (
    "RAW DSLR photograph, not a painting, not concept art, not an illustration. "
    "Full-body photo of a 30-year-old man, apocalyptic survivor, slight three-quarter view facing right. "
    "Weathered olive drab field jacket with real cloth folds at the shoulders. Dark charcoal gray work pants, "
    "the pants are gray not green. Worn brown leather lace-up tactical boots, soles visible. "
    "Tan canvas backpack straps on both shoulders. A dark baseball cap, not a boonie hat and not a wide-brim hat. "
    "Clear tactical goggles pushed up on the cap brim and forehead, eyes fully uncovered. "
    "Realistic eyebrows, eyes, cheeks, nose, lips, jaw, and short stubble. Five fingers on each relaxed hand. "
    "Entire body from cap to boot soles inside the frame. Flat pure white studio background, no wall, no floor, "
    "no shadow. Photoreal skin pores."
)

KOLORS_CLOSE_PROMPT = (
    "RAW DSLR close-up photograph, not a painting, not concept art, not an illustration. "
    "Face and collar of a 30-year-old man, slight three-quarter view. Realistic cheek volume, nose wings, "
    "lips, jaw, short stubble, eyebrows, and both eyes. Dark baseball cap. Clear tactical goggles rest on "
    "the cap brim and forehead and do not cover the eyes. Olive field-jacket collar with cloth texture. "
    "Chin and cap fully in frame. Flat pure white background. Natural skin pores, photoreal."
)

KOLORS_NEGATIVE = (
    NEGATIVE + ", painting, painterly, concept art, digital painting, illustration, brush strokes, "
    "oil painting, comic, cel shading, wide brim hat, boonie hat, cowboy hat, green pants, "
    "goggles covering eyes, wall, concrete background"
)

MASTER_PROMPT = (
    "Photorealistic full-length studio photograph of one man about 30 years old, an apocalyptic survivor, "
    "standing relaxed in a slight three-quarter view facing toward image right. Weathered olive-drab field "
    "jacket with natural shoulder drape, sleeve wrinkles and visible cloth weave. Dark gray work trousers "
    "with knee creases. Worn brown leather lace-up tactical boots, both soles fully visible. Tan canvas "
    "backpack straps over both shoulders. Dark baseball cap, clear tactical goggles pushed up on the brim "
    "and forehead, eyes and face completely uncovered. Realistic face: eyebrows, eyes, cheek volume, nose "
    "wings, lips, jaw, short stubble. Both hands relaxed at his sides with five fingers each. The entire "
    "body from the top of the cap to the bottom of both boot soles is fully inside the frame, with a wide "
    "empty margin above the cap, below the soles, and on both sides. Seamless flat pure white background, "
    "no floor, no contact shadow, no gradient, no text, no logo. Real photograph, natural skin pores, "
    "not a cartoon, not an illustration, not pixel art, not a 3D game character."
)

LOCK = (
    "The exact same man as the reference photo, same face, same short stubble, same weathered olive-drab "
    "field jacket, same dark gray work trousers, same brown lace-up tactical boots, same tan canvas backpack "
    "straps, same dark baseball cap with tactical goggles pushed up on the brim and not covering the eyes. "
    "Photorealistic real fabric and skin. Seamless flat pure white background, no floor, no shadow, no text, "
    "no second person, no cartoon, no illustration, no pixel art. "
)

FULL_FRAME = (
    "Keep the complete body from the top of the cap to the bottom of both boot soles fully inside the frame "
    "with empty white margin on every side. "
)

POSES: dict[str, dict] = {
    "closeup_face": {
        "kind": "closeup",
        "seed": 7041201,
        "prompt": (
            LOCK
            + "Cinematic close-up of his face and jacket collar, slight three-quarter angle. Sharp realistic "
            "facial volume: cheek planes, nose wings, lips, jaw, short stubble, eyebrows, and both eyes. "
            "Cap brim and goggles rest on the forehead. Jacket collar cloth is visible. Chin and cap stay "
            "fully in frame. White background."
        ),
    },
    "standing_side": {
        "kind": "body",
        "seed": 7041301,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "Change the viewpoint to a true side profile facing image right. Natural standing pose, arms "
            "relaxed, both boots fully visible, weight on both feet."
        ),
    },
    "standing_3q": {
        "kind": "body",
        "seed": 7041302,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "Slight three-quarter view facing toward image right, almost frontal. Natural standing pose, "
            "arms at the sides, both boots fully visible."
        ),
    },
    "walk_00": {
        "kind": "body",
        "seed": 7041400,
        "support": "front",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, walking. The left foot is forward and its heel is striking "
            "the ground, the right foot trails behind, both arms in a natural opposite swing."
        ),
    },
    "walk_01": {
        "kind": "body",
        "seed": 7041401,
        "support": "sole",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, walking through the passing position. Weight is on the "
            "left stance leg. The right leg is swinging forward and passing the left shin. Arms in mid swing."
        ),
    },
    "walk_02": {
        "kind": "body",
        "seed": 7041412,
        "support": "front",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, the opposite walk contact from a left-lead stride. "
            "The far leg reaches forward toward image right and that heel is just striking the ground. "
            "The near leg, closer to the camera, trails behind toward image left with the heel lifted. "
            "The near thigh is behind the far thigh so this is not the same pose as a near-leg-forward step. "
            "Arms in a natural opposite swing. No car."
        ),
    },
    "walk_03": {
        "kind": "body",
        "seed": 7041403,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, slowing from a walk into a still stand. Both feet are under "
            "the body, weight settling onto both boots, arms lowering toward the sides."
        ),
    },
    "turn_00": {
        "kind": "body",
        "seed": 7041510,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, standing still, head in profile looking right, arms at the "
            "sides, both feet planted. The background is completely empty pure white. Do not draw a car, vehicle, "
            "door, wheel, or any other object."
        ),
    },
    "turn_01": {
        "kind": "body",
        "seed": 7041501,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "Same planted stance. The torso rotates slightly toward the camera and the head turns into a clear "
            "three-quarter view so the nose bridge, cheek, lips, jaw, and eyes are visible as he glances. "
            "Feet stay planted on the ground."
        ),
    },
    "turn_02": {
        "kind": "body",
        "seed": 7041502,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "Same planted stance. The head turns back toward image right and the gaze aims down toward where "
            "a car door handle would be, at upper-waist height on the right. Feet stay planted."
        ),
    },
    "reach_00": {
        "kind": "body",
        "seed": 7041600,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right, standing ready. The right shoulder has just started to move "
            "and the right elbow is beginning to lift away from the ribcage. The hand is still near the waist. "
            "Both feet planted. No car, no door."
        ),
    },
    "reach_01": {
        "kind": "body",
        "seed": 7041601,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right. The right shoulder and elbow lift the forearm forward to "
            "upper-waist height, just below the ribcage, about 56 percent of his height from the ground. That "
            "is well below the shoulders and well above the knees. Wrist extended, five fingers open, reaching "
            "toward image right. Feet planted. No car, no door."
        ),
    },
    "reach_02": {
        "kind": "body",
        "seed": 7041602,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right. The right arm is extended forward. The open hand, palm "
            "half open with five separate fingers, is at upper-waist height just below the ribcage, about 56 "
            "percent of body height from the soles, as if about to touch a door handle. Not overhead, not at "
            "the knee. Feet planted. No car, no door, only the man on white."
        ),
    },
    "reach_03": {
        "kind": "body",
        "seed": 7041615,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right. His left arm hangs straight down and does not move. "
            "His right forearm is horizontal and parallel to the floor, at the height of his belt and navel, "
            "below the chest pocket and far below the chin and shoulders. The right hand is a closed fist "
            "reaching forward of the belt, thumb over the fingers, gripping nothing. There is no object in "
            "the hand. The fist must not rise to the shoulder or the face. No car."
        ),
    },
    "reach_04": {
        "kind": "body",
        "seed": 7041614,
        "support": "both",
        "prompt": (
            LOCK + FULL_FRAME
            + "True side profile facing image right. Only the right arm moves. The left arm hangs down and stays "
            "down. He has pulled his closed right fist back a short distance: the elbow is bent behind the wrist, "
            "the fist is still in front of the stomach at upper-waist height, about 56 percent of body height, "
            "and nothing is in the hand. Do not draw a flashlight, handle, tool, or any object. Weight shifts "
            "slightly backward. No car."
        ),
    },
}

BODY_ORDER = [
    "standing_side",
    "standing_3q",
    "walk_00",
    "walk_01",
    "walk_02",
    "walk_03",
    "turn_00",
    "turn_01",
    "turn_02",
    "reach_00",
    "reach_01",
    "reach_02",
    "reach_03",
    "reach_04",
]


def _sidecar(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".json")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def task_spent() -> float:
    total = 0.0
    for entry in read_ledger().get("entries", []):
        if str(entry.get("tag", "")).startswith(TAG):
            total += float(entry.get("estimated_cost_usd") or 0)
    return total


def _quote(size: tuple[int, int], edit: bool) -> float:
    megapixels = (size[0] * size[1]) / 1_000_000
    rate = 0.010 if edit else 0.005
    return megapixels * rate * 1.08


def _reserve(size: tuple[int, int], edit: bool, label: str) -> None:
    quote = _quote(size, edit)
    spent = task_spent()
    if spent + quote > TASK_BUDGET_USD:
        raise SystemExit(
            f"stop {label}: spent ${spent:.4f} + quote ${quote:.4f} would pass ${TASK_BUDGET_USD:.2f}"
        )
    print(f"[budget] {label} spent ${spent:.4f} quote ${quote:.4f}", flush=True)


def _copy_with_sidecar(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    side = _sidecar(src)
    if side.is_file():
        shutil.copyfile(side, _sidecar(dest))


def quick_framing(path: Path) -> dict:
    """Cheap full-body crop check. Does not accept or reject artistic quality."""
    rgb = np.asarray(Image.open(path).convert("RGB"))
    height, width = rgb.shape[:2]
    sample = rgb.astype(np.float32)
    margin = max(8, min(height, width) // 40)
    corners = np.concatenate([
        sample[:margin, :margin].reshape(-1, 3),
        sample[:margin, -margin:].reshape(-1, 3),
        sample[-margin:, :margin].reshape(-1, 3),
        sample[-margin:, -margin:].reshape(-1, 3),
    ], axis=0)
    background = np.median(corners, axis=0)
    distance = np.linalg.norm(sample - background, axis=-1)
    foreground = (distance > 26).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground, 8)
    if count <= 1:
        return {"ok": False, "reason": "no subject", "w": width, "h": height}
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    ys, xs = np.where(labels == best)
    top = int(ys.min())
    bottom = int(ys.max())
    left = int(xs.min())
    right = int(xs.max())
    sub_h = bottom - top + 1
    sub_w = right - left + 1
    info = {
        "w": width,
        "h": height,
        "top": top,
        "bottom_margin": height - 1 - bottom,
        "left": left,
        "right_margin": width - 1 - right,
        "sub_h": sub_h,
        "sub_w": sub_w,
        "height_frac": round(sub_h / height, 3),
        "fg_frac": round(float((labels == best).mean()), 3),
    }
    reasons = []
    if info["top"] < 6:
        reasons.append("cropped head")
    if info["bottom_margin"] < 6:
        reasons.append("cropped feet")
    if info["left"] < 4 or info["right_margin"] < 4:
        reasons.append("cropped side")
    if not 0.52 <= info["height_frac"] <= 0.94:
        reasons.append("bad scale")
    if info["fg_frac"] < 0.03:
        reasons.append("tiny subject")
    info["ok"] = not reasons
    info["reason"] = ", ".join(reasons)
    return info


def generate_refs(force: bool) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    jobs = (
        ("ref_kolors_full.png", KOLORS_FULL_PROMPT, KOLORS_FULL, 7041011),
        ("ref_kolors_closeup.png", KOLORS_CLOSE_PROMPT, KOLORS_CLOSE, 7041012),
    )
    for name, prompt, size, seed in jobs:
        dest = RAW / name
        if dest.is_file() and not force:
            print(f"[skip] {name}", flush=True)
            continue
        print(f"[kolors] {name} {size} seed {seed}", flush=True)
        kolors(
            prompt,
            negative=KOLORS_NEGATIVE,
            size=size,
            seed=seed,
            steps=24,
            guidance=7.5,
            out=dest,
        )
        print(f"[ok] {dest}", flush=True)


def generate_master(force: bool, tries: int) -> Path:
    dest = RAW / "master_full_3q.png"
    if dest.is_file() and not force:
        print("[skip] master_full_3q.png", flush=True)
        return dest
    REJECTS.mkdir(parents=True, exist_ok=True)
    best: tuple[int, Path, dict] | None = None
    for seed in MASTER_SEEDS[: max(1, tries)]:
        attempt = REJECTS / f"master_{seed}.png"
        _reserve(FULL_SIZE, edit=False, label=f"master {seed}")
        print(f"[klein_t2i] master seed {seed} {FULL_SIZE}", flush=True)
        klein_t2i(
            MASTER_PROMPT,
            size=FULL_SIZE,
            seed=seed,
            out=attempt,
            tag=f"{TAG}-master-{seed}",
        )
        framing = quick_framing(attempt)
        print(f"[frame] seed {seed} {json.dumps(framing, ensure_ascii=False)}", flush=True)
        score = 0
        if framing.get("ok"):
            score += 100
        score += min(int(framing.get("top", 0)), 80)
        score += min(int(framing.get("bottom_margin", 0)), 80)
        if best is None or score > best[0]:
            best = (score, attempt, framing)
        if framing.get("ok"):
            _copy_with_sidecar(attempt, dest)
            print(f"[accept] master seed {seed}", flush=True)
            return dest
    if best is None:
        raise SystemExit("master generation produced nothing")
    _copy_with_sidecar(best[1], dest)
    print(f"[keep] best-effort master {best[1].name} {best[2].get('reason', '')}", flush=True)
    return dest


def _edit_reference(path: Path) -> str:
    """Data-URL reference. fal's GCS upload currently returns HTTP 400 Invalid storage type."""
    buffer = io.BytesIO()
    with Image.open(path) as image:
        image.convert("RGB").save(buffer, format="JPEG", quality=92)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return "data:image/jpeg;base64," + encoded


def generate_edits(force: bool, only: set[str], seed_override: int) -> None:
    master = RAW / "master_full_3q.png"
    if not master.is_file():
        raise SystemExit(f"missing master: {master}")
    reference = _edit_reference(master)
    failures: list[str] = []
    for name, spec in POSES.items():
        if only and name not in only:
            continue
        dest = RAW / f"{name}.png"
        if dest.is_file() and not force:
            print(f"[skip] {name}", flush=True)
            continue
        size = CLOSE_SIZE if spec["kind"] == "closeup" else FULL_SIZE
        seed = seed_override if seed_override and only else int(spec["seed"])
        _reserve(size, edit=True, label=name)
        print(f"[klein_edit] {name} seed {seed} {size}", flush=True)
        try:
            klein_edit(
                spec["prompt"],
                [reference],
                size=size,
                seed=seed,
                out=dest,
                tag=f"{TAG}-{name}-{seed}",
            )
        except Exception as exc:
            failures.append(name)
            print(f"[fail] {name} {type(exc).__name__}: {redact(str(exc)[:240])}", flush=True)
            continue
        if spec["kind"] == "body":
            framing = quick_framing(dest)
            print(f"[frame] {name} {json.dumps(framing, ensure_ascii=False)}", flush=True)
        else:
            print(f"[ok] {name}", flush=True)
    if failures:
        print(f"[fail-list] {', '.join(failures)}", flush=True)


HANDLE_RISE = 168
HANDLE_LO = 160
HANDLE_HI = 178
REACH_FIX_ORDER = ("reach_01", "reach_02", "reach_03", "reach_04")
REACH_FIX_BUDGET = 0.12
_REACH_FIX = {
    "reach_01": (
        "Edit the first photo. The second image only marks the door-handle height with a red line at the hip belt; "
        "do not copy any red line or red dot. Keep this exact man, face, olive jacket, gray pants, brown boots, cap, "
        "backpack, white background, and both feet. Change only the right arm: the right shoulder starts to move, "
        "the elbow leaves the ribs slightly bent, and the forearm begins to reach forward while angling downward "
        "about 15 degrees. The open hand arrives at waist/hip-belt height, level with the bottom hem of the jacket, "
        "not horizontal at the chest or shoulder. Left arm stays down. Five fingers. No car."
    ),
    "reach_02": (
        "Edit the first photo. The second image only marks the door-handle height with a red line at the hip belt; "
        "do not copy any red line or red dot. Keep this exact man, clothes, feet, and white background. "
        "Right forearm angled downward 15 degrees, elbow slightly bent beside the ribs. The hand stays extended "
        "forward of the body, at waist/hip-belt height, level with the jacket hem and the red line, gripping toward "
        "a low car door handle. Palm half open, five separate fingers. Not a horizontal chest-high point. "
        "Do not drop the arm against the thigh. Left arm hangs down. No car, no red marks."
    ),
    "reach_03": (
        "Edit the first photo. The second image only marks the door-handle height with a red line at the hip belt; "
        "do not copy any red line or red dot. Keep this exact man, clothes, feet, and white background. "
        "Right forearm angled downward 15 degrees from a slightly bent elbow at the ribs. The right hand is at "
        "waist/hip-belt height, on the red line, closed in a grip around a horizontal door handle. Thumb, knuckles, "
        "wrist, and jacket cuff stay connected. Not at chest height. Left arm hangs down. No extra object, no car, no red marks."
    ),
    "reach_04": (
        "Edit the first photo. The second image only marks the door-handle height with a red line at the hip belt; "
        "do not copy any red line or red dot. Keep this exact man, clothes, feet, and white background. "
        "He keeps gripping at waist/hip-belt height, on the red line, and pulls backward. The elbow draws back, "
        "the shoulder turns slightly, and his weight shifts a little rearward. The hand must not rise to the chest. "
        "Right forearm stays angled slightly downward. Left arm hangs down. No car, no red marks."
    ),
}


def _has_copied_guide(rgb: np.ndarray) -> bool:
    red = rgb[..., 0].astype(np.int16)
    green = rgb[..., 1].astype(np.int16)
    blue = rgb[..., 2].astype(np.int16)
    mark = (red > 180) & (green < 90) & (blue < 90)
    return bool((mark.mean(axis=1) > 0.12).any())


def measure_reach_hand(path: Path) -> dict:
    """Hand rise above the sole after the same 300px scale used for playback."""
    rgb = np.asarray(Image.open(path).convert("RGB"))
    cut = matte_rgba(rgb)
    sprite = scale_to_body(cut, TARGET_H)
    alpha = sprite[..., 3]
    bounds = _opaque_bounds(alpha, 32)
    if bounds is None:
        raise RuntimeError(f"no subject in {path.name}")
    top, sole = bounds[1], bounds[3]
    tip = hand_tip(sprite, top, sole)
    body_h = sole - top + 1
    rise = int(sole - tip[1])
    torso = alpha[top + int(body_h * 0.22): top + int(body_h * 0.42)] >= 32
    cols = np.where(torso.any(axis=0))[0]
    torso_right = int(cols.max()) if len(cols) else int(tip[0])
    extended = int(tip[0]) >= torso_right + max(8, int(body_h * 0.04))
    return {
        "rise_px": rise,
        "ratio": round(rise / max(body_h, 1), 4),
        "body_h": int(body_h),
        "tip": tip,
        "extended": bool(extended),
        "guide_copied": _has_copied_guide(rgb),
        "sprite": sprite,
    }


def build_handle_guide() -> Path:
    """Standing plate with a red belt-height line. A guide for the editor, not a character drawing."""
    rgb = np.asarray(Image.open(RAW / "standing_side.png").convert("RGB")).copy()
    cut = matte_rgba(rgb)
    ys, xs = np.where(cut[..., 3] >= 32)
    top, bot = int(ys.min()), int(ys.max())
    y_line = int(round(bot - 0.56 * (bot - top + 1)))
    y0 = max(0, y_line - 2)
    y1 = min(rgb.shape[0], y_line + 3)
    rgb[y0:y1, :, 0] = 255
    rgb[y0:y1, :, 1] = 32
    rgb[y0:y1, :, 2] = 32
    dot_x = min(rgb.shape[1] - 24, int(xs.max()) + 36)
    yy, xx = np.ogrid[:rgb.shape[0], :rgb.shape[1]]
    dot = (xx - dot_x) ** 2 + (yy - y_line) ** 2 <= 16 ** 2
    ring = dot & ((xx - dot_x) ** 2 + (yy - y_line) ** 2 >= 8 ** 2)
    rgb[ring] = (255, 32, 32)
    REJECTS.mkdir(parents=True, exist_ok=True)
    path = REJECTS / "hand_height_guide.png"
    Image.fromarray(rgb, "RGB").save(path)
    print(f"[guide] {path} line_y={y_line}", flush=True)
    return path


def _accept_reach(metrics: dict) -> bool:
    return (
        HANDLE_LO <= int(metrics["rise_px"]) <= HANDLE_HI
        and bool(metrics["extended"])
        and not bool(metrics["guide_copied"])
    )


def correct_reach_height() -> None:
    """Lower reach_01..04 onto the door handle. Leaves the master, face, walk, and turn untouched."""
    start = task_spent()
    guide = _edit_reference(build_handle_guide())
    print(f"[reach-fix] start ${start:.4f} extra cap ${REACH_FIX_BUDGET:.2f}", flush=True)
    for index, name in enumerate(REACH_FIX_ORDER):
        src = RAW / f"{name}.png"
        if not src.is_file():
            raise SystemExit(f"missing {src}")
        backup = REJECTS / f"{name}_before_height.png"
        if not backup.is_file():
            shutil.copyfile(src, backup)
        baseline = measure_reach_hand(backup)
        print(
            f"[base] {name} rise={baseline['rise_px']}px ratio={baseline['ratio']} extended={baseline['extended']}",
            flush=True,
        )
        best_path: Path | None = None
        best_metrics: dict | None = None
        for attempt_index, seed in enumerate((7041631 + index, 7041641 + index)):
            if task_spent() - start + _quote(FULL_SIZE, True) > REACH_FIX_BUDGET:
                print("[budget] reach-fix extra cap reached", flush=True)
                break
            attempt = REJECTS / f"{name}_h{seed}.png"
            _reserve(FULL_SIZE, True, f"{name} height {seed}")
            prompt = _REACH_FIX[name]
            if attempt_index == 1:
                prompt += (
                    " The previous result was still too high. Drop the hand further, to the belt buckle and "
                    "the bottom hem of the jacket, while keeping the forearm reaching forward."
                )
            print(f"[klein_edit] {name} height seed {seed}", flush=True)
            klein_edit(
                prompt,
                [_edit_reference(backup), guide],
                size=FULL_SIZE,
                seed=seed,
                out=attempt,
                tag=f"{TAG}-{name}-h{seed}",
            )
            framing = quick_framing(attempt)
            metrics = measure_reach_hand(attempt)
            print(
                f"[measure] {name} seed {seed} rise={metrics['rise_px']}px ratio={metrics['ratio']} "
                f"extended={metrics['extended']} guide={metrics['guide_copied']} frame={framing.get('reason', 'ok')}",
                flush=True,
            )
            if not framing.get("ok") or metrics["guide_copied"] or not metrics["extended"]:
                continue
            if best_metrics is None or abs(metrics["rise_px"] - HANDLE_RISE) < abs(best_metrics["rise_px"] - HANDLE_RISE):
                best_path, best_metrics = attempt, metrics
            if _accept_reach(metrics):
                best_path, best_metrics = attempt, metrics
                break
        if best_path is not None and best_metrics is not None and (
            _accept_reach(best_metrics)
            or abs(best_metrics["rise_px"] - HANDLE_RISE) + 6 < abs(baseline["rise_px"] - HANDLE_RISE)
        ):
            _copy_with_sidecar(best_path, src)
            print(f"[keep] {name} rise={best_metrics['rise_px']}px", flush=True)
        else:
            shutil.copyfile(backup, src)
            print(f"[revert] {name} kept the previous plate", flush=True)
    print(f"[reach-fix] extra ${task_spent() - start:.4f}", flush=True)


def export_reach_frames() -> None:
    """Repaint only the four reach frames on the existing foot anchor."""
    contract_path = ACTOR / "actor_frames.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    side = next(frame for frame in contract["actions"]["idle"]["frames"])
    anchor = tuple(int(v) for v in side["foot"])
    with Image.open(FRAMES / "standing_side.png") as sample:
        canvas_size = sample.size
    measures = _read_json(MEASUREMENTS)
    by_name = {item["name"]: item for item in measures.get("frames", [])}
    for name in REACH_FIX_ORDER:
        rgb = np.asarray(Image.open(RAW / f"{name}.png").convert("RGB"))
        cut = matte_rgba(rgb)
        Image.fromarray(cut, "RGBA").save(RAW / f"cut_{name}.png")
        sprite = scale_to_body(cut, TARGET_H)
        fx, fy = foot_point(sprite[..., 3], "both")
        dest_x = anchor[0] - fx
        dest_y = anchor[1] - fy
        width = max(canvas_size[0], dest_x + sprite.shape[1] + 8, 8)
        height = max(canvas_size[1], dest_y + sprite.shape[0] + 8, 8)
        shift_x = 8 if dest_x < 8 else 0
        shift_y = 8 if dest_y < 8 else 0
        if shift_x:
            width += shift_x
        if shift_y:
            height += shift_y
        canvas = np.zeros((height, width, 4), np.uint8)
        _blit(canvas, sprite, dest_x + shift_x, dest_y + shift_y)
        foot = foot_point(canvas[..., 3], "both")
        bounds = _opaque_bounds(canvas[..., 3], 32)
        if bounds is None:
            raise RuntimeError(f"{name} missed the canvas")
        top = bounds[1]
        tip = hand_tip(canvas, top, foot[1])
        body_h = foot[1] - top + 1
        Image.fromarray(canvas, "RGBA").save(FRAMES / f"{name}.png")
        entry = by_name.get(name, {"name": name})
        entry.update({
            "name": name,
            "file": f"frames/{name}.png",
            "raw": f"raw/{name}.png",
            "cut": f"raw/cut_{name}.png",
            "canvas": [int(width), int(height)],
            "body_h": int(body_h),
            "foot": [int(foot[0]), int(foot[1])],
            "head_top": int(top),
            "support": "both",
            "hand_tip": [int(tip[0]), int(tip[1])],
            "hand_height_ratio": round((foot[1] - tip[1]) / max(body_h, 1), 4),
            "halo": halo_stats(canvas),
        })
        by_name[name] = entry
        print(
            f"[reach-out] {name} body={body_h} foot={entry['foot']} hand={entry['hand_tip']} "
            f"rise={foot[1] - tip[1]} ratio={entry['hand_height_ratio']}",
            flush=True,
        )
    measures["frames"] = [by_name[item["name"]] if item["name"] in by_name else item for item in measures.get("frames", [])]
    for name in REACH_FIX_ORDER:
        if not any(item.get("name") == name for item in measures["frames"]):
            measures["frames"].append(by_name[name])
    MEASUREMENTS.write_text(json.dumps(measures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    packed = []
    for name in REACH_FIX_ORDER:
        item = by_name[name]
        packed.append({"file": item["file"], "foot": item["foot"], "hand_tip": item["hand_tip"]})
    contract["actions"]["door_open"]["frames"] = packed
    contract_path.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_reach_height_check(by_name)
    print(f"[json] {contract_path}", flush=True)


def _write_reach_height_check(by_name: dict) -> None:
    thumbs = []
    font = _font(16)
    for name in REACH_FIX_ORDER:
        with Image.open(FRAMES / f"{name}.png") as image:
            rgba = np.array(image.convert("RGBA"))
        foot_y = int(by_name[name]["foot"][1])
        line_y = foot_y - HANDLE_RISE
        dark = np.zeros_like(rgba)
        dark[..., 0] = 24
        dark[..., 1] = 24
        dark[..., 2] = 24
        dark[..., 3] = 255
        alpha = rgba[..., 3:4].astype(np.float32) / 255.0
        comp = rgba[..., :3].astype(np.float32) * alpha + dark[..., :3].astype(np.float32) * (1.0 - alpha)
        pic = Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8), "RGB")
        draw = ImageDraw.Draw(pic)
        draw.line([(0, line_y), (pic.width, line_y)], fill=(255, 40, 40), width=2)
        tip = by_name[name]["hand_tip"]
        draw.ellipse((tip[0] - 4, tip[1] - 4, tip[0] + 4, tip[1] + 4), outline=(255, 220, 0), width=2)
        rise = foot_y - int(tip[1])
        labeled = Image.new("RGB", (pic.width, pic.height + 22), (16, 16, 16))
        labeled.paste(pic, (0, 22))
        ImageDraw.Draw(labeled).text((4, 2), f"{name}  {rise}px", fill=(240, 240, 240), font=font)
        thumbs.append(labeled)
    gap = 6
    sheet = Image.new("RGB", (sum(item.width for item in thumbs) + gap * (len(thumbs) + 1), max(item.height for item in thumbs)), (12, 12, 12))
    x = gap
    for thumb in thumbs:
        sheet.paste(thumb, (x, 0))
        x += thumb.width + gap
    dest = ACTOR / "reach_height_check.png"
    sheet.save(dest)
    print(f"[check] {dest}", flush=True)


def _background_color(sample: np.ndarray) -> np.ndarray:
    height, width = sample.shape[:2]
    margin = max(8, min(height, width) // 36)
    corners = np.concatenate([
        sample[:margin, :margin].reshape(-1, 3),
        sample[:margin, -margin:].reshape(-1, 3),
        sample[-margin:, :margin].reshape(-1, 3),
        sample[-margin:, -margin:].reshape(-1, 3),
    ], axis=0)
    return np.median(corners, axis=0)


def matte_rgba(rgb: np.ndarray) -> np.ndarray:
    """Key a flat studio backdrop, then GrabCut, despill, and a 1px edge."""
    height, width = rgb.shape[:2]
    sample = rgb.astype(np.float32)
    background = _background_color(sample)
    distance = np.linalg.norm(sample - background[None, None, :], axis=-1)
    luminance = sample.mean(axis=-1)
    saturation = sample.max(axis=-1) - sample.min(axis=-1)
    white_plate = float(background.mean()) > 200 and float(background.max() - background.min()) < 30
    if white_plate:
        sure_bg = (distance < 14) | ((luminance > 240) & (saturation < 16) & (distance < 34))
        sure_fg = (distance > 48) & (luminance < 238)
    else:
        red, green, blue = sample[..., 0], sample[..., 1], sample[..., 2]
        chroma = (green > red + 22) & (green > blue + 22) & (green > 110)
        sure_bg = (distance < 22) | chroma
        sure_fg = distance > 60

    sure_bg_u8 = sure_bg.astype(np.uint8)
    count, labels = cv2.connectedComponents(sure_bg_u8, connectivity=4)
    border_ids = set(int(v) for v in np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])) if int(v) != 0)
    flood = np.isin(labels, list(border_ids)) if border_ids else np.zeros((height, width), dtype=bool)

    mask = np.full((height, width), cv2.GC_PR_FGD, np.uint8)
    mask[sure_bg] = cv2.GC_PR_BGD
    mask[flood] = cv2.GC_BGD
    mask[sure_fg & ~flood] = cv2.GC_FGD
    mask[:2, :] = cv2.GC_BGD
    mask[-2:, :] = cv2.GC_BGD
    mask[:, :2] = cv2.GC_BGD
    mask[:, -2:] = cv2.GC_BGD

    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(bgr, mask, None, bgd_model, fgd_model, 4, cv2.GC_INIT_WITH_MASK)
        foreground = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
    except cv2.error:
        foreground = ~flood & (distance > 30)

    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground.astype(np.uint8), 8)
    if count <= 1:
        raise RuntimeError("matte found no subject")
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if int(stats[best, cv2.CC_STAT_AREA]) < (height * width) * 0.02:
        raise RuntimeError("matte subject is too small")
    foreground = labels == best

    inverse = (~foreground).astype(np.uint8)
    hcount, hlabels = cv2.connectedComponents(inverse, 4)
    hborders = set(int(v) for v in np.unique(np.concatenate([
        hlabels[0, :], hlabels[-1, :], hlabels[:, 0], hlabels[:, -1],
    ])) if int(v) != 0)
    holes = np.zeros_like(foreground)
    for index in range(1, hcount):
        if index not in hborders:
            holes[hlabels == index] = True
    foreground = foreground | holes
    foreground = cv2.morphologyEx(
        foreground.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8),
    ) > 0

    # Drop the pale contact shadow and white floor that GrabCut often keeps under boots.
    # Boot rubber is darker; leather highlights stay saturated. This only runs on the lower body.
    ys_fg = np.where(foreground)[0]
    if len(ys_fg):
        y_floor = int(ys_fg.min() + 0.70 * (int(ys_fg.max()) - int(ys_fg.min())))
        neutral_floor = (luminance > 208) & (saturation < 18) & (distance < 82)
        foreground[y_floor:, :] &= ~neutral_floor[y_floor:, :]

    dist_in = cv2.distanceTransform(foreground.astype(np.uint8), cv2.DIST_L2, 3)
    foreground[foreground & (dist_in < 2.2) & (distance < 16)] = False
    dist_in = cv2.distanceTransform(foreground.astype(np.uint8), cv2.DIST_L2, 3)

    alpha = np.clip(dist_in / 1.2, 0.0, 1.0)
    color_alpha = np.clip((distance - 9.0) / 26.0, 0.0, 1.0)
    rim = dist_in < 1.7
    alpha[rim] = np.minimum(alpha[rim], color_alpha[rim])
    dist_out = cv2.distanceTransform((~foreground).astype(np.uint8), cv2.DIST_L2, 3)
    outer = (~foreground) & (dist_out <= 1.05) & (distance > 14) & (distance < 64)
    alpha[outer] = np.maximum(alpha[outer], np.clip((distance[outer] - 14.0) / 46.0, 0.0, 0.4))

    coverage = alpha[..., None]
    unmixed = np.clip((sample - background * (1.0 - coverage)) / np.maximum(coverage, 1e-3), 0, 255)
    mixed = sample.copy()
    blend = (alpha > 0.02) & (alpha < 0.98)
    mixed[blend] = unmixed[blend]
    green_plate = float(background[1]) > float(background[0]) + 18 and float(background[1]) > float(background[2]) + 18
    if green_plate:
        spill = alpha > 0
        spill &= mixed[..., 1] > np.maximum(mixed[..., 0], mixed[..., 2]) + 3
        mixed[spill, 1] = np.maximum(mixed[..., 0], mixed[..., 2])[spill]

    rgba = np.zeros((height, width, 4), np.uint8)
    rgba[..., :3] = np.clip(np.round(mixed), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(np.round(alpha * 255), 0, 255).astype(np.uint8)
    rgba[rgba[..., 3] == 0, :3] = 0
    return rgba


def _opaque_bounds(alpha: np.ndarray, thresh: int = 32) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(alpha >= thresh)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _premul_resize(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    premultiplied = np.concatenate([rgba[..., :3].astype(np.float32) * alpha, rgba[..., 3:4].astype(np.float32)], axis=-1)
    resized = cv2.resize(premultiplied, size, interpolation=cv2.INTER_AREA)
    coverage = resized[..., 3:4] / 255.0
    rgb = np.clip(np.round(resized[..., :3] / np.maximum(coverage, 1e-4)), 0, 255).astype(np.uint8)
    out = np.zeros((size[1], size[0], 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.clip(np.round(resized[..., 3]), 0, 255).astype(np.uint8)
    out[out[..., 3] < 4] = 0
    out[out[..., 3] == 0, :3] = 0
    return out


def scale_to_body(rgba: np.ndarray, target: int = TARGET_H) -> np.ndarray:
    """Scale so the opaque cap-to-sole span is ``target`` pixels."""
    current = rgba
    for _ in range(3):
        bounds = _opaque_bounds(current[..., 3], 24)
        if bounds is None:
            raise RuntimeError("empty cutout")
        x0, y0, x1, y1 = bounds
        crop = current[y0:y1 + 1, x0:x1 + 1]
        opaque_h = y1 - y0 + 1
        scale = target / max(opaque_h, 1)
        new_w = max(1, int(round(crop.shape[1] * scale)))
        new_h = max(1, int(round(crop.shape[0] * scale)))
        resized = _premul_resize(crop, (new_w, new_h))
        check = _opaque_bounds(resized[..., 3], 32)
        if check is None:
            raise RuntimeError("scaled cutout vanished")
        got = check[3] - check[1] + 1
        current = resized
        if abs(got - target) <= 1:
            break
    return current


def _clusters(xs: np.ndarray, gap: int = 10) -> list[np.ndarray]:
    if len(xs) == 0:
        return []
    ordered = np.sort(xs.astype(np.int32))
    groups: list[list[int]] = [[int(ordered[0])]]
    for value in ordered[1:]:
        if int(value) - groups[-1][-1] > gap:
            groups.append([int(value)])
        else:
            groups[-1].append(int(value))
    return [np.asarray(group, dtype=np.int32) for group in groups]


def foot_point(alpha: np.ndarray, support: str) -> tuple[int, int]:
    """Supporting-sole contact. Y is the lowest opaque sole row."""
    opaque = alpha >= 32
    ys, xs = np.where(opaque)
    if len(ys) == 0:
        raise RuntimeError("no opaque pixels for foot")
    y_sole = int(ys.max())
    band = opaque[max(0, y_sole - 2):y_sole + 1]
    row_xs = np.where(band.any(axis=0))[0]
    groups = _clusters(row_xs, gap=12)
    if not groups:
        return int(np.median(xs)), y_sole
    if support == "front":
        chosen = max(groups, key=lambda group: int(group.max()))
        fx = int(np.median(chosen))
    elif support == "back":
        chosen = min(groups, key=lambda group: int(group.min()))
        fx = int(np.median(chosen))
    elif support == "both":
        fx = int(np.median(row_xs))
    else:
        # The only sole on the ground line, or the cluster nearest the torso.
        if len(groups) == 1:
            fx = int(np.median(groups[0]))
        else:
            top = int(ys.min())
            torso = opaque[top + int((y_sole - top) * 0.38): top + int((y_sole - top) * 0.62)]
            cols = np.where(torso.any(axis=0))[0]
            center = float(np.median(cols)) if len(cols) else float(np.median(xs))
            chosen = min(groups, key=lambda group: abs(float(np.median(group)) - center))
            fx = int(np.median(chosen))
    return fx, y_sole


def hand_tip(rgba: np.ndarray, top: int, sole: int) -> list[int]:
    """Forward fingertip in the waist-to-chest band, preferring skin."""
    alpha = rgba[..., 3]
    rgb = rgba[..., :3].astype(np.int16)
    body_h = max(1, sole - top + 1)
    y0 = top + int(body_h * 0.30)
    y1 = top + int(body_h * 0.72)
    y0 = max(0, min(y0, rgba.shape[0] - 1))
    y1 = max(y0 + 1, min(y1, rgba.shape[0]))
    region = alpha[y0:y1] >= 32
    red, green, blue = rgb[y0:y1, :, 0], rgb[y0:y1, :, 1], rgb[y0:y1, :, 2]
    skin = region & (red > 95) & (red > green + 6) & (red > blue + 12) & (red < 245)
    use = skin if int(skin.sum()) >= 25 else region
    if not use.any():
        return [int(rgba.shape[1] // 2), int((y0 + y1) // 2)]
    ys, xs = np.where(use)
    xmax = int(xs.max())
    selected = xs >= xmax - 2
    hx = int(np.median(xs[selected]))
    hy = int(np.median(ys[selected])) + y0
    return [hx, hy]


def _blit(canvas: np.ndarray, sprite: np.ndarray, x: int, y: int) -> None:
    sh, sw = sprite.shape[:2]
    ch, cw = canvas.shape[:2]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(cw, x + sw)
    y1 = min(ch, y + sh)
    if x1 <= x0 or y1 <= y0:
        raise RuntimeError("sprite fell outside the canvas")
    sx0 = x0 - x
    sy0 = y0 - y
    canvas[y0:y1, x0:x1] = sprite[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]


def halo_stats(rgba: np.ndarray) -> dict:
    alpha = rgba[..., 3]
    rgb = rgba[..., :3].astype(np.float32)
    transparent = (alpha < 12).astype(np.uint8)
    near = cv2.dilate(transparent, np.ones((3, 3), np.uint8)) > 0
    edge = (alpha >= 16) & near
    count = int(edge.sum())
    if count == 0:
        return {"edge_px": 0, "white_edge": 0.0, "green_edge": 0.0}
    luminance = rgb.mean(axis=-1)
    saturation = rgb.max(axis=-1) - rgb.min(axis=-1)
    white = edge & (luminance > 228) & (saturation < 16)
    green = edge & (rgb[..., 1] > rgb[..., 0] + 16) & (rgb[..., 1] > rgb[..., 2] + 16)
    return {
        "edge_px": count,
        "white_edge": round(float(white.sum()) / count, 4),
        "green_edge": round(float(green.sum()) / count, 4),
    }


def build_frames() -> dict:
    FRAMES.mkdir(parents=True, exist_ok=True)
    scaled: dict[str, dict] = {}
    for name in BODY_ORDER:
        src = RAW / f"{name}.png"
        if not src.is_file():
            print(f"[miss] {name}", flush=True)
            continue
        rgb = np.asarray(Image.open(src).convert("RGB"))
        print(f"[matte] {name} {rgb.shape[1]}x{rgb.shape[0]}", flush=True)
        cut = matte_rgba(rgb)
        Image.fromarray(cut, "RGBA").save(RAW / f"cut_{name}.png")
        sprite = scale_to_body(cut, TARGET_H)
        support = str(POSES[name].get("support", "both"))
        fx, fy = foot_point(sprite[..., 3], support)
        bounds = _opaque_bounds(sprite[..., 3], 32)
        if bounds is None:
            raise RuntimeError(f"{name} lost its pixels")
        scaled[name] = {
            "sprite": sprite,
            "fx": fx,
            "fy": fy,
            "support": support,
            "body_h": bounds[3] - bounds[1] + 1,
        }

    if not scaled:
        raise SystemExit("no full-body plates to cut out")

    foot_x = MARGIN + max(item["fx"] for item in scaled.values())
    foot_y = MARGIN + max(item["fy"] for item in scaled.values())
    canvas_w = max(
        foot_x + (item["sprite"].shape[1] - item["fx"]) + MARGIN
        for item in scaled.values()
    )
    canvas_h = foot_y + BOTTOM_PAD + 1
    print(f"[canvas] {canvas_w}x{canvas_h} foot=({foot_x},{foot_y})", flush=True)

    measurements = []
    for name, item in scaled.items():
        canvas = np.zeros((canvas_h, canvas_w, 4), np.uint8)
        _blit(canvas, item["sprite"], foot_x - item["fx"], foot_y - item["fy"])
        alpha = canvas[..., 3]
        bounds = _opaque_bounds(alpha, 32)
        if bounds is None:
            raise RuntimeError(f"{name} missed the canvas")
        fx, fy = foot_point(alpha, item["support"])
        # Snap by the measured contact so the recorded sole is the sole.
        shift_x = foot_x - fx
        shift_y = foot_y - fy
        if shift_x or shift_y:
            moved = np.zeros_like(canvas)
            _blit(moved, canvas, shift_x, shift_y)
            canvas = moved
            fx, fy = foot_point(canvas[..., 3], item["support"])
        out = FRAMES / f"{name}.png"
        Image.fromarray(canvas, "RGBA").save(out)
        top = int(np.where(canvas[..., 3] >= 32)[0].min())
        body_h = fy - top + 1
        entry = {
            "name": name,
            "file": f"frames/{name}.png",
            "raw": f"raw/{name}.png",
            "cut": f"raw/cut_{name}.png",
            "canvas": [canvas_w, canvas_h],
            "body_h": int(body_h),
            "foot": [int(fx), int(fy)],
            "head_top": int(top),
            "support": item["support"],
            "halo": halo_stats(canvas),
        }
        if name.startswith("reach_"):
            tip = hand_tip(canvas, top, fy)
            entry["hand_tip"] = tip
            entry["hand_height_ratio"] = round((fy - tip[1]) / max(body_h, 1), 4)
        measurements.append(entry)
        extra = ""
        if "hand_height_ratio" in entry:
            extra = f" hand_ratio={entry['hand_height_ratio']}"
        print(
            f"[frame-out] {name} body={body_h}px foot={entry['foot']}{extra} "
            f"white={entry['halo']['white_edge']} green={entry['halo']['green_edge']}",
            flush=True,
        )

    close_src = RAW / "closeup_face.png"
    if close_src.is_file():
        close_rgb = np.asarray(Image.open(close_src).convert("RGB"))
        close_cut = matte_rgba(close_rgb)
        Image.fromarray(close_cut, "RGBA").save(RAW / "cut_closeup_face.png")

    payload = {
        "canvas": [int(canvas_w), int(canvas_h)],
        "foot_anchor": [int(foot_x), int(foot_y)],
        "frames": measurements,
    }
    MEASUREMENTS.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_contract(measurements)
    return payload


def _write_contract(measurements: list[dict]) -> None:
    by_name = {item["name"]: item for item in measurements}

    def pack(name: str, hand: bool = False) -> dict:
        item = by_name[name]
        body = {"file": item["file"], "foot": item["foot"]}
        if hand:
            body["hand_tip"] = item["hand_tip"]
        return body

    contract = {
        "char_id": CHAR_ID,
        "target_height_px": TARGET_H,
        "px_per_m": PX_PER_M,
        "actions": {
            "walk": {
                "fps": 8,
                "loop": True,
                "frames": [pack(f"walk_0{i}") for i in range(4) if f"walk_0{i}" in by_name],
            },
            "head_turn": {
                "fps": 6,
                "loop": False,
                "frames": [pack(f"turn_0{i}") for i in range(3) if f"turn_0{i}" in by_name],
            },
            "door_open": {
                "fps": 6,
                "loop": False,
                "frames": [pack(f"reach_0{i}", hand=True) for i in range(5) if f"reach_0{i}" in by_name],
            },
            "idle": {
                "fps": 2,
                "loop": True,
                "frames": [pack("standing_side")] if "standing_side" in by_name else [],
            },
        },
        "dirs": {},
    }
    if "standing_3q" in by_name:
        contract["dirs"]["front"] = pack("standing_3q")
        contract["dirs"]["three_quarter"] = pack("standing_3q")
    if "standing_side" in by_name:
        contract["dirs"]["side"] = pack("standing_side")
    path = ACTOR / "actor_frames.json"
    path.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[json] {path}", flush=True)


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype("arial.ttf", size)
    except OSError:
        return ImageFont.load_default()


def _fit_thumb(path: Path, height: int) -> Image.Image:
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
    scale = height / max(rgba.height, 1)
    width = max(1, int(round(rgba.width * scale)))
    return rgba.resize((width, height), Image.Resampling.LANCZOS)


def build_sheet() -> Path:
    """Contact sheet of references, face, and the normalized action frames."""
    rows: list[tuple[str, list[Path]]] = []

    def existing(paths: list[Path]) -> list[Path]:
        return [path for path in paths if path.is_file()]

    refs = existing([
        RAW / "ref_kolors_full.png",
        RAW / "ref_kolors_closeup.png",
        RAW / "cut_closeup_face.png" if (RAW / "cut_closeup_face.png").is_file() else RAW / "closeup_face.png",
        RAW / "master_full_3q.png",
        FRAMES / "standing_3q.png" if (FRAMES / "standing_3q.png").is_file() else RAW / "standing_3q.png",
        FRAMES / "standing_side.png" if (FRAMES / "standing_side.png").is_file() else RAW / "standing_side.png",
    ])
    if refs:
        rows.append(("refs / face / master / stand", refs))
    for title, names in (
        ("walk", [f"walk_0{i}" for i in range(4)]),
        ("head turn", [f"turn_0{i}" for i in range(3)]),
        ("door reach", [f"reach_0{i}" for i in range(5)]),
    ):
        paths = []
        for name in names:
            frame = FRAMES / f"{name}.png"
            raw = RAW / f"{name}.png"
            if frame.is_file():
                paths.append(frame)
            elif raw.is_file():
                paths.append(raw)
        if paths:
            rows.append((title, paths))
    if not rows:
        raise SystemExit("nothing to put on the contact sheet")

    thumb_h = 340
    label_h = 22
    gap = 8
    font = _font(15)
    fitted: list[tuple[str, list[Image.Image]]] = []
    width = 0
    for title, paths in rows:
        thumbs = [_fit_thumb(path, thumb_h) for path in paths]
        row_w = gap + sum(thumb.width + gap for thumb in thumbs)
        width = max(width, row_w, 640)
        fitted.append((title, thumbs))
    height = gap + sum(label_h + thumb_h + gap for _, thumbs in fitted)
    sheet = Image.new("RGB", (width, height), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    y = gap
    for title, thumbs in fitted:
        draw.text((gap, y), title, fill=(230, 230, 230), font=font)
        y += label_h
        x = gap
        for thumb in thumbs:
            sheet.paste(thumb, (x, y), thumb)
            x += thumb.width + gap
        y += thumb_h + gap
    dest = ACTOR / "actor_contact_sheet.png"
    sheet.save(dest, format="PNG")
    print(f"[sheet] {dest} {sheet.size}", flush=True)
    return dest


def _source_rows() -> list[dict]:
    rows = []
    names = ["ref_kolors_full.png", "ref_kolors_closeup.png", "master_full_3q.png", *[f"{name}.png" for name in POSES]]
    for name in names:
        path = RAW / name
        side = _read_json(_sidecar(path))
        if not path.is_file() and not side:
            continue
        rows.append({
            "file": f"raw/{name}",
            "provider": side.get("provider", ""),
            "model": side.get("model", ""),
            "seed": side.get("seed", ""),
            "size": side.get("size", ""),
            "input_hash": side.get("input_hash", ""),
            "cost_usd": side.get("estimated_cost_usd", side.get("cost_usd", "")),
            "cached": side.get("cached", ""),
            "prompt": side.get("prompt", ""),
        })
    return rows


def write_report() -> None:
    measures = _read_json(MEASUREMENTS)
    sources = _source_rows()
    spent = round(sum(float(row["cost_usd"] or 0) for row in sources if row["cost_usd"] != ""), 6)
    ledger = round(task_spent(), 6)
    lines = [
        "# apoc_survivor 写实选角报告",
        "",
        "人物像素全部来自 SiliconFlow Kolors 与 fal.ai FLUX.2 Klein 的真实生图。",
        "本地只做白底抠图、身高归一和脚底对齐，没有用几何图形画人。",
        "",
        "## 花费",
        "",
        f"- 本目录 sidecar 合计：${spent:.4f}",
        f"- 账本中 `{TAG}*` 条目合计：${ledger:.4f}",
        f"- 本任务上限：$0.45",
        "",
        "## 来源",
        "",
        "| 文件 | provider | model | seed | size | cost_usd | cached | input_hash |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in sources:
        size = row["size"]
        size_text = "x".join(str(v) for v in size) if isinstance(size, list) else str(size)
        lines.append(
            f"| `{row['file']}` | {row['provider']} | `{row['model']}` | {row['seed']} | {size_text} | "
            f"{row['cost_usd']} | {row['cached']} | `{row['input_hash']}` |"
        )
    lines.extend(["", "## 提示词", ""])
    for row in sources:
        prompt = str(row["prompt"]).replace("\n", " ")
        lines.append(f"### `{row['file']}`")
        lines.append("")
        lines.append(prompt if prompt else "（无 sidecar）")
        lines.append("")
    lines.extend([
        "## 测量",
        "",
        f"- 目标身高：{TARGET_H} px = 1.75 m，{PX_PER_M} px/m",
        f"- 画布：{measures.get('canvas', [])}，统一脚锚点：{measures.get('foot_anchor', [])}",
        "",
        "| 帧 | 画布 | 人物高 px | 脚底 | 伸手 | 伸手高度占比 | 白边 | 绿边 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for item in measures.get("frames", []):
        lines.append(
            f"| `{item['file']}` | {item.get('canvas', '')} | {item.get('body_h', '')} | {item.get('foot', '')} | "
            f"{item.get('hand_tip', '')} | {item.get('hand_height_ratio', '')} | "
            f"{item.get('halo', {}).get('white_edge', '')} | {item.get('halo', {}).get('green_edge', '')} |"
        )
    lines.extend([
        "",
        "## 视觉验收",
        "",
        "<!-- visual -->",
        "待看图后填写。",
        "<!-- /visual -->",
        "",
    ])
    marker_start = "<!-- visual -->"
    marker_end = "<!-- /visual -->"
    if REPORT.is_file():
        old = REPORT.read_text(encoding="utf-8")
        if marker_start in old and marker_end in old:
            kept = old.split(marker_start, 1)[1].split(marker_end, 1)[0].strip()
            if kept and kept != "待看图后填写。":
                text = "\n".join(lines)
                text = text.replace(
                    f"{marker_start}\n待看图后填写。\n{marker_end}",
                    f"{marker_start}\n{kept}\n{marker_end}",
                )
                REPORT.write_text(text + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
                print(f"[report] {REPORT}", flush=True)
                return
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"[report] {REPORT}", flush=True)


def _parse_only(value: str) -> set[str]:
    return {part.strip() for part in value.split(",") if part.strip()}


GRIP_BUDGET = 0.08
_GRIP_PROMPTS = {
    "reach_03": (
        "Edit this photo only. Keep the same man, the same feet, and the same right arm exactly where it is. "
        "Do not raise the arm, the elbow, or the hand. The hand stays at hip-belt height. "
        "Only close the right fingers into a clear grip around a horizontal door handle: thumb over the fingers, "
        "five fingers wrapping, wrist connected to the jacket cuff. Left arm stays down. "
        "White background. No red line, no car, no second arm."
    ),
    "reach_04": (
        "Edit this photo only. Keep the gripping right hand at the exact same hip-belt height. "
        "Do not lift the hand toward the chest or shoulder. Bend the elbow a little backward and lean the torso "
        "slightly rearward, as if pulling a car door open. The fist stays closed at belt height. "
        "Same man, same clothes, left arm down, white background. No red line, no car, no second arm."
    ),
    "reach_01": (
        "The first photo is the man just starting to move his shoulder. The second photo is the same man with his "
        "right arm already lowered to hip-belt height. Make a pose between them: elbow just leaving the ribs, "
        "forearm beginning to reach forward and downward. The hand must stay as low as the second photo, at the "
        "belt, not up at the chest or chin. Same man and clothes, left arm down, white background. "
        "No red line, no car, no second arm."
    ),
}


def _grip_ok(metrics: dict, name: str) -> bool:
    rise = int(metrics["rise_px"])
    if metrics.get("guide_copied"):
        return False
    if name in ("reach_03", "reach_04"):
        return 153 <= rise <= 183
    return 150 <= rise <= 190


def grip_from_reach02() -> None:
    """Build the grip and pull from the low reach_02 plate, not from the standing side view."""
    global TASK_BUDGET_USD
    source = RAW / "reach_02_raw.png"
    if not source.is_file():
        shutil.copyfile(RAW / "reach_02.png", source)
    start = task_spent()
    TASK_BUDGET_USD = start + GRIP_BUDGET
    reference = _edit_reference(source)
    print(f"[grip] source {source.name} start ${start:.4f} cap ${GRIP_BUDGET:.2f}", flush=True)
    produced: dict[str, Path] = {}
    for index, name in enumerate(("reach_03", "reach_04", "reach_01")):
        backup = REJECTS / f"{name}_before_grip.png"
        current = RAW / f"{name}.png"
        if current.is_file() and not backup.is_file():
            shutil.copyfile(current, backup)
        base_metrics = measure_reach_hand(current) if current.is_file() else None
        images = [reference]
        if name == "reach_04" and "reach_03" in produced:
            images = [_edit_reference(produced["reach_03"])]
        if name == "reach_01":
            images = [_edit_reference(RAW / "reach_00.png"), reference]
        best_path = None
        best_metrics = None
        for attempt_index, seed in enumerate((7041661 + index, 7041671 + index)):
            if task_spent() - start + 0.0136 > GRIP_BUDGET:
                print("[budget] grip cap reached", flush=True)
                break
            attempt = REJECTS / f"{name}_g{seed}.png"
            prompt = _GRIP_PROMPTS[name]
            if attempt_index:
                prompt += " The previous edit raised the hand. Put the hand back down to hip-belt height."
            _reserve(FULL_SIZE, True, f"{name} grip {seed}")
            print(f"[klein_edit] {name} grip seed {seed} refs={len(images)}", flush=True)
            klein_edit(
                prompt,
                images,
                size=FULL_SIZE,
                seed=seed,
                out=attempt,
                tag=f"{TAG}-{name}-g{seed}",
            )
            framing = quick_framing(attempt)
            metrics = measure_reach_hand(attempt)
            print(
                f"[measure] {name} seed {seed} rise={metrics['rise_px']}px ratio={metrics['ratio']} "
                f"frame={framing.get('reason') or 'ok'}",
                flush=True,
            )
            if not framing.get("ok"):
                continue
            if best_metrics is None or abs(metrics["rise_px"] - HANDLE_RISE) < abs(best_metrics["rise_px"] - HANDLE_RISE):
                best_path, best_metrics = attempt, metrics
            if _grip_ok(metrics, name):
                best_path, best_metrics = attempt, metrics
                break
        if best_path is not None and best_metrics is not None and (
            _grip_ok(best_metrics, name)
            or (
                base_metrics is not None
                and abs(best_metrics["rise_px"] - HANDLE_RISE) + 8 < abs(base_metrics["rise_px"] - HANDLE_RISE)
            )
        ):
            _copy_with_sidecar(best_path, current)
            produced[name] = current
            print(f"[keep] {name} rise={best_metrics['rise_px']}px", flush=True)
        else:
            if backup.is_file():
                shutil.copyfile(backup, current)
            print(f"[revert] {name}", flush=True)
    print(f"[grip] extra ${task_spent() - start:.4f}", flush=True)


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Generate the apoc_survivor realism casting set")
    parser.add_argument(
        "--phase",
        choices=("setup", "refs", "master", "edits", "cutout", "sheet", "report", "reach-fix", "reach-grip", "all"),
        default="all",
    )
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--only", default="", help="comma-separated pose names for --phase edits")
    parser.add_argument("--seed", type=int, default=0, help="replacement seed when --only is set")
    parser.add_argument("--tries", type=int, default=3, help="master framing attempts")
    args = parser.parse_args(argv)
    only = _parse_only(args.only)
    phase = args.phase
    if phase in ("setup", "refs", "all"):
        generate_refs(args.force)
    if phase in ("setup", "master", "all"):
        generate_master(args.force, args.tries)
    if phase in ("edits", "all"):
        generate_edits(args.force, only, args.seed)
    if phase == "reach-fix":
        correct_reach_height()
        export_reach_frames()
        write_report()
    if phase == "reach-grip":
        grip_from_reach02()
        export_reach_frames()
        write_report()
    if phase in ("cutout", "all"):
        build_frames()
    if phase in ("sheet", "cutout", "all"):
        build_sheet()
    if phase in ("report", "cutout", "all"):
        write_report()
    print(f"[spent] ${task_spent():.4f}", flush=True)


if __name__ == "__main__":
    main()
