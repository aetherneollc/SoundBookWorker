"""Turn an AI 2x2 character sheet into contract section 6 frames, and compare routes.

Route A post-processes a generated board. Route B is the deterministic template in
``gen_character.py`` when that module exists, otherwise a local contract baseline.
Nothing here writes into ``godot_pixel/library``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import pixelize  # noqa: E402

CELL_W, CELL_H = 48, 64
FOOT_X, FOOT_Y = 24, 60
TARGET_HEIGHT = 54
COMPARE_ACTIONS = ("idle", "walk", "reach", "use", "sit")
REQUIRED_ACTIONS = ("idle", "walk", "reach", "use", "react", "sit")
OPTIONAL_ACTIONS = ("talk", "phone", "drink", "wave", "sad", "run")
ACTION_FRAMES = {
    "idle": 2,
    "walk": 6,
    "reach": 2,
    "use": 2,
    "react": 2,
    "sit": 1,
}
ACTION_ROWS = {name: index for index, name in enumerate(ACTION_FRAMES)}
ACTION_META = {
    "idle": {"fps": 2, "loop": True},
    "walk": {"fps": 8, "loop": True, "stride_px": 4},
    "reach": {"fps": 6, "loop": False},
    "use": {"fps": 6, "loop": False},
    "react": {"fps": 6, "loop": False},
    "sit": {"fps": 1, "loop": False},
}
EXPERIMENT_DIR = PIPELINE / "_experiments" / "char_ai"
MAX_KLEIN_CALLS = 2
EXPERIMENT_BUDGET_USD = Decimal("0.15")
PERSONA = {
    "gender": "f",
    "age": "adult",
    "build": "regular",
    "skin": "light",
    "hair_style": "long",
    "hair_color": "black",
    "top": "hoodie",
    "top_color": "gray",
    "bottom": "skirt",
    "bottom_color": "navy",
    "shoes_color": "blue",
    "accessory": "none",
}
SEEDS = {
    "idle": 20261202,
    "walk": 20261203,
    "reach": 20261204,
    "use": 20261205,
    "sit": 20261206,
}
_POSES = {
    "idle": "four idle frames, standing still, arms down, only a tiny breathing change",
    "walk": "a four-frame side-view walk cycle facing right: contact, down, passing, up",
    "reach": "four frames reaching forward with the near arm, both feet planted",
    "use": "four frames using a small object in front of the chest, both feet planted",
    "sit": "four frames sitting in side view, body lowered, seat on the same ground line",
}
_CHARACTER = (
    "one fictional young woman with long straight black hair, light skin, "
    "a loose gray hoodie, a navy blue knee-length skirt, and blue shoes"
)
_NEGATIVE = (
    "text, watermark, logo, signature, scenery, furniture, shadow, ground stripe, "
    "multiple people, front view, back view, photorealistic, 3d, blur, cropped feet, cropped head"
)


def action_prompt(action: str) -> str:
    """Prompt for one 2x2 green-screen board of ``action``."""
    return (
        "A clean pixel-art character sprite sheet, exactly 2 columns by 2 rows, "
        "four equal panels of the same character. Thick pure green gutters form a plus sign "
        "between the panels. The entire background is flat chroma-key green #00FF00. "
        "No outer frame, no text, no shadow, no scenery. Full body in every panel, same scale, "
        "side view facing right, thick dark outline, flat colors. "
        f"Character: {_CHARACTER}. Action: {_POSES[action]}."
    )


def resolve_palette(palette=None):
    """Use ``character`` when it exists, otherwise ``night`` then ``day``."""
    if palette is not None:
        return pixelize.load_palette(palette)
    last = None
    for name in ("character", "night", "day"):
        try:
            return pixelize.load_palette(name)
        except FileNotFoundError as exc:
            last = exc
    raise FileNotFoundError("no character, night, or day palette") from last


def split_board(image) -> list[Image.Image]:
    """Crop the cross gutter and outer ink frame, then return TL, TR, BL, BR."""
    rgba = _trim_ink_frame(_as_rgba(image))
    top, bottom = _halves(rgba, axis=0)
    left, right = _halves(rgba, axis=1)
    cells = []
    for rows, cols in ((top, left), (top, right), (bottom, left), (bottom, right)):
        cells.append(Image.fromarray(np.ascontiguousarray(rgba[rows, cols]), "RGBA"))
    return cells


def extract_subject(image, tolerance: float = 48) -> Image.Image:
    """Drop a flat backdrop and crop the main connected subject."""
    cleaned = _best_clean(image, tolerance)
    rgba = _as_rgba(cleaned)
    keep = _subject_mask(rgba)
    if not keep.any():
        return Image.fromarray(np.zeros_like(rgba), "RGBA")
    ys, xs = np.where(keep)
    crop = rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1].copy()
    visible = keep[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    crop[..., 3] = np.where(visible, 255, 0)
    crop[~visible, :3] = 0
    return Image.fromarray(crop, "RGBA")


def panel_foot_drift(image, tolerance: float = 48) -> float:
    """How far the subject's sole sits from row 60 if the panel is scaled to 64px."""
    rgba = _as_rgba(_best_clean(image, tolerance))
    keep = _subject_mask(rgba)
    if not keep.any():
        return float(CELL_H)
    sole = int(np.where(keep)[0].max())
    mapped = int(round(float(sole) * (CELL_H - 1) / max(rgba.shape[0] - 1, 1)))
    return float(abs(mapped - FOOT_Y))


def align_frame(image, *, cell=(CELL_W, CELL_H), foot=(FOOT_X, FOOT_Y), target_height=TARGET_HEIGHT):
    """Scale the subject to about ``target_height`` and pin its sole to ``foot``."""
    rgba = _binary(_as_rgba(image))
    opaque = rgba[..., 3] >= 128
    if not opaque.any():
        canvas = np.zeros((cell[1], cell[0], 4), dtype=np.uint8)
        return Image.fromarray(canvas, "RGBA"), {"foot_drift_after_px": float(cell[1]), "height": 0, "foot_x_error_px": float(cell[0])}
    ys, xs = np.where(opaque)
    crop = rgba[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    src_h, src_w = crop.shape[:2]
    new_h = int(target_height)
    new_w = max(1, int(round(src_w * (new_h / src_h))))
    if new_w > cell[0] - 2:
        new_w = cell[0] - 2
        new_h = max(1, int(round(src_h * (new_w / src_w))))
    scaled = _binary(np.array(Image.fromarray(crop, "RGBA").resize((new_w, new_h), Image.Resampling.NEAREST)))
    point = _foot_point(scaled)
    foot_x, foot_y = point if point is not None else (new_w // 2, new_h - 1)
    dest_x = int(foot[0]) - foot_x
    dest_y = int(foot[1]) - foot_y
    canvas = np.zeros((int(cell[1]), int(cell[0]), 4), dtype=np.uint8)
    _paste(canvas, scaled, dest_x, dest_y)
    placed = _foot_point(canvas)
    if placed is not None and placed[1] != int(foot[1]):
        canvas = _shift_exact(canvas, int(foot[1]) - placed[1], 0)
        placed = _foot_point(canvas)
    drift = float(CELL_H if placed is None else abs(placed[1] - int(foot[1])))
    x_error = float(cell[0] if placed is None else abs(placed[0] - int(foot[0])))
    height = _height_of(canvas)
    return Image.fromarray(_binary(canvas), "RGBA"), {
        "foot_drift_after_px": drift,
        "foot_x_error_px": x_error,
        "height": height,
    }


def frames_from_board(image, *, palette=None, frame_count=None, tolerance: float = 48) -> dict:
    """Slice one 2x2 board into quantized 48x64 frames and measure them."""
    started = time.perf_counter()
    palette = resolve_palette(palette)
    frames = []
    infos = []
    for cell in split_board(image):
        before = panel_foot_drift(cell, tolerance)
        subject = extract_subject(cell, tolerance)
        if _opaque_count(subject) < 24:
            continue
        source_h = subject.size[1]
        aligned, info = align_frame(subject)
        info["foot_drift_before_px"] = before
        info["source_height_px"] = int(source_h)
        info["color_deviation"] = color_deviation(aligned, palette)
        quantized = pixelize.quantize(aligned, palette)
        point = frame_foot_point(quantized)
        info["foot_drift_after_px"] = float(CELL_H if point is None else abs(point[1] - FOOT_Y))
        info["foot_x_error_px"] = float(CELL_W if point is None else abs(point[0] - FOOT_X))
        info["height"] = frame_height(quantized)
        frames.append(quantized)
        infos.append(info)
        if frame_count is not None and len(frames) >= int(frame_count):
            break
    metrics = _summarize(frames, infos)
    metrics["seconds"] = round(time.perf_counter() - started, 4)
    return {"frames": frames, "metrics": metrics}


def color_deviation(image, palette) -> float:
    """Share of opaque pixels whose RGB is not already in ``palette``."""
    palette = resolve_palette(palette)
    rgba = _as_rgba(image)
    opaque = rgba[..., 3] >= 128
    if not opaque.any():
        return 0.0
    colors = rgba[opaque][:, :3].astype(np.uint8)
    known = np.array(palette.colors, dtype=np.uint8)
    hit = np.all(colors[:, None, :] == known[None, :, :], axis=2).any(axis=1)
    return float((~hit).mean())


def frame_foot_point(image):
    return _foot_point(_as_rgba(image))


def frame_foot_drift(image) -> float:
    point = frame_foot_point(image)
    if point is None:
        return float(CELL_H)
    return float(abs(point[1] - FOOT_Y))


def frame_height(image) -> int:
    return _height_of(_as_rgba(image))


def mask_iou(left, right) -> float:
    a = _as_rgba(left)[..., 3] >= 128
    b = _as_rgba(right)[..., 3] >= 128
    union = np.logical_or(a, b).sum()
    if union == 0:
        return 1.0
    return float(np.logical_and(a, b).sum() / union)


def compose_sheet(frames_by_action) -> Image.Image:
    """Stack actions in contract row order. Missing frames stay transparent."""
    columns = max(ACTION_FRAMES.values())
    sheet = Image.new("RGBA", (columns * CELL_W, len(ACTION_FRAMES) * CELL_H), (0, 0, 0, 0))
    for name, frames in frames_by_action.items():
        if name not in ACTION_ROWS:
            continue
        row = ACTION_ROWS[name]
        for index, frame in enumerate(frames):
            sheet.paste(frame.convert("RGBA"), (index * CELL_W, row * CELL_H))
    return sheet


def write_character_pack(out_dir, frames_by_action, *, name="", persona=None, source=None) -> dict:
    """Write a contract section 6 pack. Refuses paths under ``library/``."""
    destination = Path(out_dir)
    _guard_output(destination)
    destination.mkdir(parents=True, exist_ok=True)
    persona = dict(persona or PERSONA)
    idle = (frames_by_action.get("idle") or [None])[0]
    height_px = frame_height(idle) if idle is not None else TARGET_HEIGHT
    actions = {}
    for action, default_count in ACTION_FRAMES.items():
        got = list(frames_by_action.get(action) or [])
        if not got:
            continue
        spec = {"row": ACTION_ROWS[action], "frames": len(got), **ACTION_META[action]}
        if action == "walk" and "stride_px" not in spec:
            spec["stride_px"] = 4
        actions[action] = spec
        del default_count
    document = {
        "schema_version": 1,
        "char_id": persona_char_id(persona),
        "name": "" if name is None else str(name),
        "tags": ["女", "青年", "连帽衫"],
        "persona": persona,
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "height_px": int(height_px) or TARGET_HEIGHT,
        "shadow_w": 20,
        "actions": actions,
    }
    payload = json.dumps(persona, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    source_doc = {
        "origin": "generated",
        "provider": "",
        "model": "",
        "prompt": "",
        "seed": 0,
        "cost_usd": 0,
        "license": "",
        "author": "",
        "source_url": "",
        "input_hash": hashlib.sha1(payload.encode("utf-8")).hexdigest(),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if source:
        source_doc.update(source)
    sheet = compose_sheet(frames_by_action)
    preview = sheet.resize((sheet.width * 2, sheet.height * 2), Image.Resampling.NEAREST)
    (destination / "character.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    (destination / "source.json").write_text(
        json.dumps(source_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    sheet.save(destination / "sheet.png")
    preview.save(destination / "preview.png")
    return document


def build_character_from_boards(boards, out_dir, *, name="", persona=None, palette="character") -> dict:
    """Slice 2x2 boards, align soles to row 60, quantize, and write a character pack."""
    frames_by_action = {}
    metrics = {}
    for action, image in dict(boards).items():
        packed = frames_from_board(
            image, palette=palette, frame_count=ACTION_FRAMES.get(action),
        )
        frames_by_action[action] = packed["frames"]
        metrics[action] = packed["metrics"]
    document = write_character_pack(
        out_dir, frames_by_action, name=name, persona=persona or PERSONA,
    )
    return {"character": document, "metrics": metrics, "frames": frames_by_action}


def synthesize_template_character(palette=None) -> dict[str, list[Image.Image]]:
    """Deterministic flat-color puppet that already meets the contract anchors.

    This is the comparison stand-in used only when ``gen_character.py`` is absent.
    """
    palette = resolve_palette(palette)
    colors = {
        "hair": palette.nearest("#16141c"),
        "skin": palette.nearest("#f0c0a0"),
        "eye": palette.role("outline")[:3],
        "top": palette.nearest("#b0b4c0"),
        "bottom": palette.nearest("#1a2a6a"),
        "shoes": palette.nearest("#2a62d0"),
        "outline": palette.role("outline")[:3],
    }
    frames = {}
    for action, count in ACTION_FRAMES.items():
        frames[action] = [
            Image.fromarray(_draw_pose(action, index, colors), "RGBA") for index in range(count)
        ]
    return frames


def measure_frames(frames, palette) -> dict:
    """Measure an already-aligned frame list. Before and after drift match."""
    infos = []
    for frame in frames:
        point = frame_foot_point(frame)
        infos.append({
            "foot_drift_before_px": frame_foot_drift(frame),
            "foot_drift_after_px": frame_foot_drift(frame),
            "foot_x_error_px": float(CELL_W if point is None else abs(point[0] - FOOT_X)),
            "height": frame_height(frame),
            "source_height_px": frame_height(frame),
            "color_deviation": color_deviation(frame, palette),
        })
    return _summarize(list(frames), infos)


def persona_char_id(persona: dict) -> str:
    canonical = json.dumps(persona, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "p_" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:10]


def run_m1(out_dir=None) -> dict:
    """Run the paid/free boards and the deterministic baseline. Writes only under ``out_dir``."""
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out_dir = Path(out_dir or EXPERIMENT_DIR)
    _guard_output(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    clock = time.perf_counter()
    route_a, calls = _generate_route_a(out_dir)
    route_a["seconds"] = round(time.perf_counter() - clock, 3)
    route_b = _measure_route_b(out_dir)
    comparison = _comparison(route_a, route_b)
    metrics = {
        "started_at": started,
        "persona": PERSONA,
        "name": "林岚",
        "route_a": route_a,
        "route_b": route_b,
        "comparison": comparison,
        "calls": calls,
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return metrics


def _generate_route_a(out_dir: Path) -> tuple[dict, list]:
    from providers.fal_client import budget_limit, ledger_path, read_ledger, redact

    _tighten_budget(read_ledger, budget_limit)
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    requested = os.environ.get("PIXEL_M1_KLEIN_ACTIONS", "idle,walk")
    klein_plan = [part.strip() for part in requested.split(",") if part.strip() in COMPARE_ACTIONS]
    klein_plan = klein_plan[:MAX_KLEIN_CALLS]
    calls = []
    boards = {}
    klein_status = None
    klein_error = ""
    for action in klein_plan:
        print(f"m1 klein {action}", flush=True)
        call = _klein_call(action, raw_dir / f"klein_{action}.png", redact)
        calls.append(call)
        if call["ok"]:
            boards[action] = call
        else:
            klein_status = call["http_status"]
            klein_error = call["error"]
            break
    if not boards:
        print("m1 kolors idle (klein unavailable)", flush=True)
        call = _kolors_call("idle", raw_dir / "kolors_idle.png")
        calls.append(call)
        if call["ok"]:
            boards["idle"] = call
    palette = resolve_palette("character")
    actions = {}
    frames_by_action = {}
    for action, call in boards.items():
        try:
            packed = frames_from_board(
                call["path"], palette=palette, frame_count=ACTION_FRAMES.get(action),
            )
        except Exception as exc:
            call["post_error"] = type(exc).__name__
            continue
        frames_by_action[action] = packed["frames"]
        metrics = packed["metrics"]
        metrics["required_frames"] = ACTION_FRAMES.get(action)
        metrics["provider"] = call["provider"]
        metrics["model"] = call["model"]
        actions[action] = metrics
        frame_dir = out_dir / "frames_a"
        frame_dir.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(packed["frames"]):
            frame.save(frame_dir / f"{action}_{index}.png")
    pack_qc = None
    if frames_by_action:
        sheet = compose_sheet(frames_by_action)
        sheet.save(out_dir / "sheet_a.png")
        _save_preview(frames_by_action, out_dir / "preview_a.png")
        write_character_pack(
            out_dir / "route_a",
            frames_by_action,
            name="林岚",
            persona=PERSONA,
            source={
                "origin": "generated",
                "provider": next(iter(boards.values())).get("provider", ""),
                "model": next(iter(boards.values())).get("model", ""),
                "prompt": action_prompt(next(iter(frames_by_action))),
                "seed": next(iter(boards.values())).get("seed", 0),
                "cost_usd": 0,
            },
        )
        from qc_pixels import qc_character
        pack_qc = qc_character(out_dir / "route_a")
    spend, paid_calls, ledger_total = _experiment_cost(calls, ledger_path())
    route = {
        "provider_note": "Klein 4B for 1-2 boards; Kolors idle board only if Klein fails.",
        "palette": palette.name,
        "klein_http_status": klein_status,
        "klein_error": klein_error,
        "api_calls": paid_calls,
        "kolors_calls": sum(
            1 for call in calls
            if call["provider"] == "siliconflow" and call["ok"] and not call.get("cached")
        ),
        "cached_calls": sum(1 for call in calls if call.get("cached")),
        "cost_usd": spend,
        "ledger_m1_usd": ledger_total,
        "qc": pack_qc,
        "actions": actions,
        "summary": _rollup(actions),
    }
    return route, calls


def _klein_call(action, out, redact) -> dict:
    from providers.fal_client import FalClientError, klein_t2i

    record = {
        "action": action, "provider": "fal", "model": "fal-ai/flux-2/klein/4b",
        "seed": SEEDS[action], "ok": False, "cached": False, "http_status": None,
        "error": "", "exc_type": "", "path": "", "seconds": 0.0, "input_hash": "",
    }
    clock = time.perf_counter()
    try:
        path = klein_t2i(
            action_prompt(action), size=(1024, 1024), seed=SEEDS[action],
            out=out, tag=f"m1-{action}",
        )
    except FalClientError as exc:
        record["seconds"] = round(time.perf_counter() - clock, 3)
        record["http_status"] = exc.status_code
        record["exc_type"] = type(exc).__name__
        record["error"] = redact(str(exc))[:300]
        return record
    except Exception as exc:
        record["seconds"] = round(time.perf_counter() - clock, 3)
        record["exc_type"] = type(exc).__name__
        record["error"] = type(exc).__name__
        return record
    record["seconds"] = round(time.perf_counter() - clock, 3)
    record["ok"] = True
    record["path"] = str(path)
    meta = _read_json(path.with_suffix(path.suffix + ".json"))
    record["cached"] = bool(meta.get("cached"))
    record["input_hash"] = str(meta.get("input_hash") or "")
    record["cost_usd"] = meta.get("estimated_cost_usd")
    return record


def _kolors_call(action, out) -> dict:
    record = {
        "action": action, "provider": "siliconflow", "model": "Kwai-Kolors/Kolors",
        "seed": SEEDS[action], "ok": False, "cached": False, "http_status": None,
        "error": "", "exc_type": "", "path": "", "seconds": 0.0, "input_hash": "",
        "cost_usd": 0.0,
    }
    clock = time.perf_counter()
    try:
        from providers.siliconflow_client import kolors
        path = kolors(
            action_prompt(action), negative=_NEGATIVE, size=(1024, 1024),
            seed=SEEDS[action], out=out,
        )
    except Exception as exc:
        record["seconds"] = round(time.perf_counter() - clock, 3)
        record["exc_type"] = type(exc).__name__
        message = str(exc)
        try:
            from providers.siliconflow_client import redact as sf_redact
            message = sf_redact(message)
        except Exception:
            message = type(exc).__name__
        record["error"] = message[:300]
        if "HTTP " in message:
            for token in message.split():
                if token.isdigit():
                    record["http_status"] = int(token)
                    break
        return record
    record["seconds"] = round(time.perf_counter() - clock, 3)
    record["ok"] = True
    record["path"] = str(path)
    meta = _read_json(Path(str(path) + ".json"))
    if not meta:
        meta = _read_json(path.with_suffix(path.suffix + ".json"))
    record["cached"] = bool(meta.get("cached"))
    record["input_hash"] = str(meta.get("input_hash") or "")
    record["cost_usd"] = meta.get("cost_usd", 0.0)
    return record


def _tighten_budget(read_ledger, budget_limit) -> None:
    """Leave at most ``EXPERIMENT_BUDGET_USD`` of room, without raising the configured cap."""
    book = read_ledger()
    spent = Decimal("0")
    for entry in book.get("entries") or []:
        if isinstance(entry, dict) and entry.get("status", "COMPLETED") in (None, "", "COMPLETED"):
            spent += Decimal(str(entry.get("estimated_cost_usd") or 0))
    configured = budget_limit()
    room = max(Decimal("0"), configured - spent)
    allowed = min(EXPERIMENT_BUDGET_USD, room)
    os.environ["PIXEL_FAL_BUDGET_USD"] = format(spent + allowed, "f")


def _experiment_cost(calls, ledger_file) -> tuple[float, int, float]:
    """Return this run's fresh Klein spend, fresh call count, and every m1 ledger dollar."""
    fresh = [
        call for call in calls
        if call.get("provider") == "fal" and call.get("ok") and not call.get("cached") and call.get("input_hash")
    ]
    hashes = {call["input_hash"] for call in fresh}
    spent = Decimal("0")
    matched = 0
    ledger_total = Decimal("0")
    for entry in _read_json(ledger_file).get("entries") or []:
        if not isinstance(entry, dict):
            continue
        if not str(entry.get("tag", "")).startswith("m1-"):
            continue
        if entry.get("status", "COMPLETED") not in (None, "", "COMPLETED"):
            continue
        amount = Decimal(str(entry.get("estimated_cost_usd") or 0))
        ledger_total += amount
        if entry.get("input_hash") in hashes:
            spent += amount
            matched += 1
    if matched == 0:
        spent = sum((Decimal(str(call.get("cost_usd") or 0)) for call in fresh), Decimal("0"))
    return float(spent), len(fresh), float(ledger_total)


def _measure_route_b(out_dir: Path) -> dict:
    from gen_character import ACTION_ORDER, build_character
    from qc_pixels import qc_character

    palette = resolve_palette("character")
    destination = out_dir / "route_b"
    _guard_output(destination)
    destination.mkdir(parents=True, exist_ok=True)
    clock = time.perf_counter()
    document = build_character(dict(PERSONA), destination, name="林岚")
    seconds = round(time.perf_counter() - clock, 4)
    qc = qc_character(destination)
    frames_by_action = _frames_from_package(destination)
    actions = {}
    for action in ACTION_ORDER:
        frames = frames_by_action.get(action) or []
        if not frames:
            continue
        metrics = measure_frames(frames, palette)
        spec = (document.get("actions") or {}).get(action) or {}
        metrics["required_frames"] = int(spec.get("frames") or len(frames))
        metrics["frame_count"] = len(frames)
        actions[action] = metrics
    preview_actions = {name: frames_by_action[name] for name in REQUIRED_ACTIONS if name in frames_by_action}
    _save_preview(preview_actions, out_dir / "preview_b.png")
    present = list(document.get("actions") or {})
    compare = {name: actions[name] for name in COMPARE_ACTIONS if name in actions}
    return {
        "source": "gen_character.build_character",
        "error": "",
        "palette": palette.name,
        "cost_usd": 0.0,
        "seconds": seconds,
        "api_calls": 0,
        "qc": qc,
        "qc_ok": qc.get("ok"),
        "foot_drift_px": (qc.get("metrics") or {}).get("foot_drift_px"),
        "off_palette": (qc.get("metrics") or {}).get("off_palette"),
        "contour_consistency": (qc.get("metrics") or {}).get("contour_consistency"),
        "measured_height_px": (qc.get("metrics") or {}).get("measured_height_px"),
        "semi_transparent": (qc.get("metrics") or {}).get("semi_transparent"),
        "actions_present": present,
        "actions_count": len(present),
        "required_complete": all(name in present for name in REQUIRED_ACTIONS),
        "optional_complete": all(name in present for name in OPTIONAL_ACTIONS),
        "char_id": document.get("char_id"),
        "height_px": document.get("height_px"),
        "actions": compare,
        "summary": _rollup(compare),
        "react_frames": len(frames_by_action.get("react") or []),
    }


def _load_gen_character():
    path = PIPELINE / "gen_character.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("pixel_gen_character", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    if not hasattr(module, "build_character"):
        return None
    return module


def _frames_from_package(package: Path) -> dict[str, list[Image.Image]]:
    meta = json.loads((package / "character.json").read_text(encoding="utf-8"))
    sheet = Image.open(package / "sheet.png").convert("RGBA")
    cell_w, cell_h = (int(part) for part in meta["cell"])
    frames = {}
    for name, spec in (meta.get("actions") or {}).items():
        row = int(spec["row"])
        count = int(spec["frames"])
        crops = []
        for index in range(count):
            box = (index * cell_w, row * cell_h, (index + 1) * cell_w, (row + 1) * cell_h)
            crops.append(sheet.crop(box))
        frames[name] = crops
    return frames


def _write_character_json(package: Path, frames_by_action, palette, origin: str) -> None:
    actions = {}
    for name, spec_count in ACTION_FRAMES.items():
        got = frames_by_action.get(name) or []
        if not got:
            continue
        actions[name] = {
            "row": ACTION_ROWS[name],
            "frames": len(got),
            "fps": {"idle": 2, "walk": 8, "reach": 6, "use": 6, "react": 6, "sit": 1}[name],
            "loop": name in {"idle", "walk"},
        }
        if name == "walk":
            actions[name]["stride_px"] = 4
    document = {
        "schema_version": 1,
        "char_id": persona_char_id(PERSONA),
        "name": "林岚",
        "tags": ["女", "青年", "连帽衫"],
        "persona": PERSONA,
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "height_px": TARGET_HEIGHT,
        "shadow_w": 20,
        "actions": actions,
        "palette": palette.name,
        "origin": origin,
    }
    (package / "character.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def _comparison(route_a: dict, route_b: dict) -> dict:
    keys = (
        "foot_drift_before_px", "foot_drift_after_px", "iou", "height_std",
        "source_height_std", "color_deviation",
    )
    table = {}
    for key in keys:
        table[key] = {"A": route_a["summary"].get(key), "B": route_b["summary"].get(key)}
    table["seconds"] = {"A": route_a.get("seconds"), "B": route_b.get("seconds")}
    table["cost_usd"] = {"A": route_a.get("cost_usd"), "B": route_b.get("cost_usd")}
    table["api_calls"] = {"A": route_a.get("api_calls"), "B": 0}
    return table


def _rollup(actions: dict) -> dict:
    def values(key):
        found = []
        for name in COMPARE_ACTIONS:
            info = actions.get(name)
            if not info or info.get(key) is None:
                continue
            found.append(float(info[key]))
        return found

    def mean(key):
        found = values(key)
        if not found:
            return None
        return round(sum(found) / len(found), 4)

    present = [name for name in COMPARE_ACTIONS if actions.get(name)]
    frames = sum(int(actions[name]["frame_count"]) for name in present)
    required = sum(ACTION_FRAMES[name] for name in COMPARE_ACTIONS)
    return {
        "actions_present": present,
        "frames": frames,
        "frames_required": required,
        "foot_drift_before_px": mean("foot_drift_before_px"),
        "foot_drift_after_px": mean("foot_drift_after_px"),
        "iou": mean("iou"),
        "height_std": mean("height_std"),
        "source_height_std": mean("source_height_std"),
        "color_deviation": mean("color_deviation"),
    }


def _summarize(frames, infos) -> dict:
    def mean(key):
        found = [float(item[key]) for item in infos if item.get(key) is not None]
        if not found:
            return None
        return round(sum(found) / len(found), 4)

    return {
        "frame_count": len(frames),
        "foot_drift_before_px": mean("foot_drift_before_px"),
        "foot_drift_after_px": mean("foot_drift_after_px"),
        "foot_x_error_px": mean("foot_x_error_px"),
        "height_mean": mean("height"),
        "height_std": round(_std([int(item["height"]) for item in infos]), 4) if infos else None,
        "source_height_std": round(_std([int(item["source_height_px"]) for item in infos if "source_height_px" in item]), 4) if infos else None,
        "color_deviation": _pixel_deviation(frames, infos),
        "iou": _mean_iou(frames),
        "frames": [
            {key: value for key, value in item.items() if key != "frames"}
            for item in infos
        ],
    }


def _pixel_deviation(frames, infos) -> float | None:
    if not infos:
        return None
    weights = []
    for frame, info in zip(frames, infos):
        count = _opaque_count(frame)
        weights.append((count, float(info.get("color_deviation") or 0.0)))
    total = sum(count for count, _deviation in weights)
    if total <= 0:
        return 0.0
    return round(sum(count * deviation for count, deviation in weights) / total, 4)


def _mean_iou(frames) -> float | None:
    if len(frames) < 2:
        return None
    scores = []
    for index in range(len(frames)):
        for other in range(index + 1, len(frames)):
            scores.append(mask_iou(frames[index], frames[other]))
    return round(sum(scores) / len(scores), 4)


def _std(values) -> float:
    if len(values) < 2:
        return 0.0
    center = sum(values) / len(values)
    return (sum((value - center) ** 2 for value in values) / len(values)) ** 0.5


def _draw_pose(action: str, frame: int, colors: dict) -> np.ndarray:
    canvas = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    body = np.zeros((CELL_H, CELL_W), dtype=bool)
    swing = [0, 3, 5, 1, -3, -5][frame % 6]
    parts = [
        ("hair", 16, 8, 14, 16),
        ("top", 15, 22, 16, 16),
        ("bottom", 16, 37, 14, 12),
        ("skin", 18, 12, 10, 12),
    ]
    if action == "reach":
        reach = 8 if frame == 0 else 12
        parts.append(("top", 30, 28, reach, 4))
    elif action == "use":
        parts.append(("top", 30, 24, 10 if frame == 0 else 8, 4))
    elif action == "sit":
        parts.append(("top", 28, 30, 6, 4))
        parts.append(("bottom", 14, 46, 18, 8))
    elif action == "walk":
        parts.append(("skin", 18, 48, 4, 8))
        parts.append(("skin", 24 + max(-4, min(4, swing)), 48, 4, 8))
        parts.append(("top", 29, 26, 4, 4))
    else:
        bob = 1 if action == "idle" and frame == 1 else 0
        parts = [(name, x, y + bob, w, h) for name, x, y, w, h in parts]
        parts.append(("top", 29, 26 + bob, 4, 4))
        parts.append(("skin", 18, 48, 4, 8))
        parts.append(("skin", 24, 48, 4, 8))
    if not (action == "idle" and frame == 1):
        parts.append(("eye", 24, 16, 2, 2))
    # A centered sole stays on row 60 so the anchor does not drift when the legs swing.
    parts.append(("shoes", 21, 56, 6, 5))
    if action == "walk":
        parts.append(("shoes", 18 + swing, 52, 5, 5))
    for name, x, y, w, h in parts:
        _stamp(canvas, body, x, y, w, h, colors[name])
    ring = np.zeros_like(body)
    ring[1:] |= body[:-1]
    ring[:-1] |= body[1:]
    ring[:, 1:] |= body[:, :-1]
    ring[:, :-1] |= body[:, 1:]
    ring &= ~body
    ring[FOOT_Y + 1:] = False
    canvas[ring, :3] = colors["outline"]
    canvas[ring, 3] = 255
    return canvas


def _stamp(canvas, body, x, y, w, h, color) -> None:
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(CELL_W, int(x) + int(w)), min(CELL_H, int(y) + int(h))
    if x1 <= x0 or y1 <= y0:
        return
    canvas[y0:y1, x0:x1, :3] = color
    canvas[y0:y1, x0:x1, 3] = 255
    body[y0:y1, x0:x1] = True


def _save_preview(frames_by_action, path: Path) -> None:
    scale = 4
    rows = [name for name in list(ACTION_FRAMES) if frames_by_action.get(name)]
    if not rows:
        return
    columns = max(len(frames_by_action[name]) for name in rows)
    sheet = Image.new(
        "RGBA",
        (columns * CELL_W * scale, len(rows) * CELL_H * scale),
        (32, 32, 40, 255),
    )
    for row, name in enumerate(rows):
        for column, frame in enumerate(frames_by_action[name]):
            big = frame.resize((CELL_W * scale, CELL_H * scale), Image.Resampling.NEAREST)
            sheet.paste(big, (column * CELL_W * scale, row * CELL_H * scale), big)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def _guard_output(path: Path) -> None:
    resolved = path.resolve()
    library = (PIPELINE.parent / "library").resolve()
    if resolved == library or library in resolved.parents:
        raise RuntimeError("refusing to write character files into the library")


def _trim_ink_frame(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[..., :3].astype(np.float32)
    height, width = rgb.shape[:2]
    row_std = rgb.std(axis=1).mean(axis=1)
    col_std = rgb.std(axis=0).mean(axis=1)
    row_lum = rgb.mean(axis=(1, 2))
    col_lum = rgb.mean(axis=(0, 2))
    row_ink = (row_std < 14) & ((row_lum < 30) | (row_lum > 245))
    col_ink = (col_std < 14) & ((col_lum < 30) | (col_lum > 245))
    max_row = max(1, int(height * 0.08))
    max_col = max(1, int(width * 0.08))
    top = 0
    while top < max_row and row_ink[top]:
        top += 1
    bottom = height
    while (height - bottom) < max_row and bottom - top > 2 and row_ink[bottom - 1]:
        bottom -= 1
    left = 0
    while left < max_col and col_ink[left]:
        left += 1
    right = width
    while (width - right) < max_col and right - left > 2 and col_ink[right - 1]:
        right -= 1
    if top == 0 and bottom == height and left == 0 and right == width:
        return rgba
    return rgba[top:bottom, left:right].copy()


def _halves(rgba: np.ndarray, axis: int) -> tuple[slice, slice]:
    length = rgba.shape[axis]
    gutter = _gutter(rgba, axis)
    if gutter is None:
        mid = length // 2
        return slice(0, mid), slice(mid, length)
    start, stop = gutter
    if start < 1 or stop > length - 1:
        mid = length // 2
        return slice(0, mid), slice(mid, length)
    return slice(0, start), slice(stop, length)


def _gutter(rgba: np.ndarray, axis: int) -> tuple[int, int] | None:
    rgb = rgba[..., :3].astype(np.float32)
    length = rgb.shape[axis]
    if axis == 0:
        std = rgb.std(axis=1).mean(axis=1)
        mean = rgb.mean(axis=1)
        lum = rgb.mean(axis=(1, 2))
    else:
        std = rgb.std(axis=0).mean(axis=1)
        mean = rgb.mean(axis=0)
        lum = rgb.mean(axis=(0, 2))
    background = _corner_color(rgb)
    distance = np.linalg.norm(mean - background, axis=1)
    ink = (std < 14) & ((lum < 30) | (lum > 245))
    gap = (std < 14) & (distance < 32)
    ink_run = _central_run(ink, length, max_frac=0.20, min_px=1)
    gap_run = _central_run(gap, length, max_frac=0.45, min_px=2)
    if ink_run and gap_run:
        if ink_run[1] >= gap_run[0] and gap_run[1] >= ink_run[0]:
            return min(ink_run[0], gap_run[0]), max(ink_run[1], gap_run[1])
        return ink_run
    return ink_run or gap_run


def _central_run(mask: np.ndarray, length: int, max_frac: float, min_px: int):
    max_width = max(min_px, int(length * max_frac))
    midpoint = length // 2

    def run_at(index: int):
        start = index
        while start > 0 and mask[start - 1]:
            start -= 1
        stop = index + 1
        while stop < length and mask[stop]:
            stop += 1
        return start, stop

    if 0 <= midpoint < length and mask[midpoint]:
        start, stop = run_at(midpoint)
        if min_px <= (stop - start) <= max_width:
            return start, stop
        return None
    best = None
    window_lo, window_hi = int(length * 0.30), int(length * 0.70)
    index = 0
    while index < length:
        if not mask[index]:
            index += 1
            continue
        start, stop = run_at(index)
        if min_px <= (stop - start) <= max_width and stop > window_lo and start < window_hi:
            distance = abs(((start + stop) / 2) - midpoint)
            if best is None or distance < best[0]:
                best = (distance, start, stop)
        index = stop
    if best is None:
        return None
    return best[1], best[2]


def _corner_color(rgb: np.ndarray) -> np.ndarray:
    height, width = rgb.shape[:2]
    patch = max(1, min(4, height // 8, width // 8))
    samples = np.concatenate([
        rgb[:patch, :patch].reshape(-1, 3),
        rgb[:patch, -patch:].reshape(-1, 3),
        rgb[-patch:, :patch].reshape(-1, 3),
        rgb[-patch:, -patch:].reshape(-1, 3),
    ])
    return np.median(samples, axis=0)


def _best_clean(image, tolerance: float):
    best = None
    for key in ("auto", "#00ff00", "#ffffff", "#000000"):
        cleaned = pixelize.remove_background(image, key, tolerance)
        score = _border_opaque_fraction(cleaned)
        if best is None or score < best[0]:
            best = (score, cleaned)
        if score <= 0.02:
            break
    return best[1]


def _border_opaque_fraction(image) -> float:
    alpha = _as_rgba(image)[..., 3]
    if alpha.size == 0:
        return 1.0
    border = np.concatenate([alpha[0, :], alpha[-1, :], alpha[:, 0], alpha[:, -1]])
    if border.size == 0:
        return 1.0
    return float((border >= 128).mean())


def _subject_mask(rgba: np.ndarray) -> np.ndarray:
    opaque = rgba[..., 3] >= 128
    labels, count = _label(opaque)
    if count < 1:
        return np.zeros(opaque.shape, dtype=bool)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    order = np.argsort(sizes)[::-1]
    largest = int(order[0])
    keep = labels == largest
    ys, xs = np.where(keep)
    y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
    for label in order[1:]:
        label = int(label)
        if sizes[label] < 16:
            continue
        cys, cxs = np.where(labels == label)
        near = (
            cys.max() >= y0 - 4 and cys.min() <= y1 + 4
            and cxs.max() >= x0 - 4 and cxs.min() <= x1 + 4
        )
        if near and sizes[label] >= sizes[largest] * 0.02:
            keep |= labels == label
    return keep


def _label(mask: np.ndarray):
    try:
        import cv2
        count, labels = cv2.connectedComponents(mask.astype(np.uint8), connectivity=8)
        return labels, int(count - 1)
    except ImportError:
        pass
    try:
        from scipy import ndimage
        labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=np.int8))
        return labels.astype(np.int32), int(count)
    except ImportError:
        return _label_python(mask)


def _label_python(mask: np.ndarray):
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    count = 0
    coords = np.argwhere(mask)
    for y, x in coords:
        y = int(y)
        x = int(x)
        if labels[y, x]:
            continue
        count += 1
        stack = [(y, x)]
        labels[y, x] = count
        while stack:
            cy, cx = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = cy + dy, cx + dx
                    if ny < 0 or nx < 0 or ny >= height or nx >= width:
                        continue
                    if mask[ny, nx] and labels[ny, nx] == 0:
                        labels[ny, nx] = count
                        stack.append((ny, nx))
    return labels, count


def _as_rgba(image) -> np.ndarray:
    if isinstance(image, np.ndarray):
        rgba = image
        if rgba.ndim != 3 or rgba.shape[2] != 4:
            raise ValueError("expected an HxWx4 array")
        return np.array(rgba, dtype=np.uint8, copy=True)
    if not isinstance(image, Image.Image):
        with Image.open(image) as handle:
            handle.load()
            image = handle.convert("RGBA")
    return np.array(image.convert("RGBA"), dtype=np.uint8)


def _binary(rgba: np.ndarray) -> np.ndarray:
    out = np.array(rgba, copy=True)
    visible = out[..., 3] >= 128
    out[..., 3] = np.where(visible, 255, 0)
    out[~visible, :3] = 0
    return out


def _foot_point(rgba: np.ndarray):
    opaque = rgba[..., 3] >= 128
    ys, xs = np.where(opaque)
    if len(ys) == 0:
        return None
    y = int(ys.max())
    sole = xs[ys == y]
    return int(round(float(np.median(sole)))), y


def _height_of(rgba: np.ndarray) -> int:
    rows = np.where((rgba[..., 3] >= 128).any(axis=1))[0]
    if len(rows) == 0:
        return 0
    return int(rows[-1] - rows[0] + 1)


def _opaque_count(image) -> int:
    return int((_as_rgba(image)[..., 3] >= 128).sum())


def _paste(canvas, sprite, dest_x, dest_y) -> None:
    src_h, src_w = sprite.shape[:2]
    dst_h, dst_w = canvas.shape[:2]
    src_x = max(0, -dest_x)
    src_y = max(0, -dest_y)
    dst_x = max(0, dest_x)
    dst_y = max(0, dest_y)
    width = min(src_w - src_x, dst_w - dst_x)
    height = min(src_h - src_y, dst_h - dst_y)
    if width <= 0 or height <= 0:
        return
    region = sprite[src_y:src_y + height, src_x:src_x + width]
    visible = region[..., 3] >= 128
    target = canvas[dst_y:dst_y + height, dst_x:dst_x + width]
    target[visible] = region[visible]


def _shift_exact(canvas, dy: int, dx: int) -> np.ndarray:
    moved = np.zeros_like(canvas)
    _paste(moved, canvas, dx, dy)
    return moved


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def main() -> int:
    metrics = run_m1()
    route_a = metrics["route_a"]
    brief = {
        "klein_http_status": route_a.get("klein_http_status"),
        "fal_api_calls": route_a.get("api_calls"),
        "fal_cost_usd": route_a.get("cost_usd"),
        "kolors_calls": route_a.get("kolors_calls"),
        "route_b": metrics["route_b"].get("source"),
        "comparison": metrics["comparison"],
    }
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
