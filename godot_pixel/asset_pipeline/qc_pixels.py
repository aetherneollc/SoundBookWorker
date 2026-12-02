#!/usr/bin/env python3
"""Quantifiable QC for pixel scenes, characters, props, stills, and scaled video."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from pixelize import Palette, load_palette

PIPELINE = Path(__file__).resolve().parent
PALETTES = PIPELINE.parent / "palettes"
TEMPLATES = {
    "street_storefront", "room_interior", "office", "corridor", "waterfront_road", "open_street",
}
REQUIRED_ACTIONS = ("idle", "walk", "reach", "use", "react", "sit")
FOOT_ACTIONS = ("idle", "walk", "reach", "use", "react")
LANES = ("far", "mid", "near")
SOURCE_KEYS = (
    "origin", "provider", "model", "prompt", "seed", "cost_usd", "license",
    "author", "source_url", "input_hash", "created_at",
)
GRID_PURITY_MIN = 0.90
SUBTITLE_TOP_RATIO = 0.72
ADULT_HEIGHT = (52, 56)
MASTER = (320, 320)


def _result(issues: list[str], metrics: dict) -> dict:
    return {"ok": not issues, "issues": issues, "metrics": metrics}


def _load_json(path: Path, issues: list[str], label: str) -> dict | None:
    if not path.is_file():
        issues.append(f"missing {label}: {path.name}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        issues.append(f"invalid JSON {label}: {error}")
        return None
    if not isinstance(data, dict):
        issues.append(f"{label} must be an object")
        return None
    return data


def _open_rgba(path: Path, issues: list[str], label: str) -> np.ndarray | None:
    if not path.is_file():
        issues.append(f"missing {label}: {path.name}")
        return None
    try:
        with Image.open(path) as handle:
            handle.load()
            return np.asarray(handle.convert("RGBA"))
    except OSError as error:
        issues.append(f"unreadable {label}: {error}")
        return None


def _palette_set(palette: Palette) -> set[tuple[int, int, int]]:
    return set(palette.colors)


def _unique_rgb(rgba: np.ndarray) -> int:
    opaque = rgba[..., 3] == 255
    if not opaque.any():
        return 0
    packed = (
        rgba[opaque, 0].astype(np.uint32) << 16
        | rgba[opaque, 1].astype(np.uint32) << 8
        | rgba[opaque, 2].astype(np.uint32)
    )
    return int(np.unique(packed).size)


def _alpha_metrics(rgba: np.ndarray) -> tuple[int, int]:
    alpha = rgba[..., 3]
    semi = int(np.count_nonzero((alpha != 0) & (alpha != 255)))
    opaque = int(np.count_nonzero(alpha == 255))
    return semi, opaque


def _off_palette(rgba: np.ndarray, palette: Palette) -> int:
    opaque = rgba[..., 3] == 255
    if not opaque.any():
        return 0
    allowed = np.array(palette.colors, dtype=np.int16)
    rgb = rgba[opaque, :3].astype(np.int16)
    match = (rgb[:, None, :] == allowed[None, :, :]).all(axis=2).any(axis=1)
    return int((~match).sum())


def _resolve_palette(palette) -> Palette | None:
    if palette is None:
        return None
    if isinstance(palette, Palette):
        return palette
    return load_palette(palette)


def qc_image(path, palette=None) -> dict:
    issues: list[str] = []
    metrics: dict = {"size": None, "unique_colors": 0, "semi_transparent": 0, "off_palette": 0}
    target = Path(path)
    rgba = _open_rgba(target, issues, "image")
    if rgba is None:
        return _result(issues, metrics)
    height, width = rgba.shape[:2]
    metrics["size"] = [width, height]
    semi, _opaque = _alpha_metrics(rgba)
    metrics["semi_transparent"] = semi
    metrics["unique_colors"] = _unique_rgb(rgba)
    if semi:
        issues.append(f"semi-transparent pixels: {semi}")
    resolved = None
    if palette is not None:
        try:
            resolved = _resolve_palette(palette)
        except (OSError, ValueError, FileNotFoundError) as error:
            issues.append(f"palette: {error}")
    if resolved is not None:
        off = _off_palette(rgba, resolved)
        metrics["off_palette"] = off
        metrics["palette"] = resolved.name
        if off:
            issues.append(f"off-palette pixels: {off}")
    return _result(issues, metrics)


def _require_source(folder: Path, issues: list[str]) -> None:
    data = _load_json(folder / "source.json", issues, "source.json")
    if data is None:
        return
    for key in SOURCE_KEYS:
        if key not in data:
            issues.append(f"source.json missing {key}")


def _check_size(rgba: np.ndarray, expected: tuple[int, int], label: str, issues: list[str]) -> None:
    height, width = rgba.shape[:2]
    if (width, height) != expected:
        issues.append(f"{label} size {width}x{height} != {expected[0]}x{expected[1]}")


def qc_scene(scene_dir, *, contact_sheet: Path | None = None) -> dict:
    issues: list[str] = []
    metrics: dict = {"size": None, "layers": [], "palette": None}
    folder = Path(scene_dir)
    data = _load_json(folder / "scene.json", issues, "scene.json")
    if data is None:
        return _result(issues, metrics)

    if data.get("schema_version") != 1:
        issues.append("schema_version must be 1")
    for field in ("scene_id", "title", "template", "palette"):
        if not data.get(field):
            issues.append(f"missing {field}")
    if data.get("template") not in TEMPLATES:
        issues.append(f"invalid template: {data.get('template')!r}")
    size = data.get("size")
    if size != [MASTER[0], MASTER[1]]:
        issues.append(f"size must be {[MASTER[0], MASTER[1]]}")
    else:
        metrics["size"] = size

    palette = None
    try:
        palette = load_palette(data.get("palette") or "night")
        metrics["palette"] = palette.name
        if not 32 <= len(palette) <= 48:
            issues.append(f"scene palette {palette.name} has {len(palette)} colors, need 32-48")
    except (OSError, ValueError, FileNotFoundError) as error:
        issues.append(f"palette: {error}")

    lanes = data.get("lanes")
    if not isinstance(lanes, dict) or any(name not in lanes for name in LANES):
        issues.append("lanes must include far, mid, near")
    else:
        metrics["lanes"] = {name: lanes[name] for name in LANES}
        for name in LANES:
            if not isinstance(lanes[name], int):
                issues.append(f"lane {name} must be int")

    walk_x = data.get("walk_x")
    if not (isinstance(walk_x, list) and len(walk_x) == 2 and all(isinstance(part, int) for part in walk_x)
            and 0 <= walk_x[0] < walk_x[1] <= MASTER[0]):
        issues.append("walk_x must be [lo, hi] within 0..320")
    else:
        metrics["walk_x"] = walk_x

    layers = data.get("layers")
    if not isinstance(layers, list) or not layers:
        issues.append("layers must be a non-empty list")
        layers = []
    files = [item.get("file") for item in layers if isinstance(item, dict)]
    metrics["layers"] = files
    if "bg.png" not in files:
        issues.append("layers must include bg.png")

    bg = _open_rgba(folder / "bg.png", issues, "bg.png")
    if bg is not None:
        _check_size(bg, MASTER, "bg.png", issues)
        if int((bg[..., 3] != 255).sum()):
            issues.append("bg.png must be fully opaque")
        if palette is not None:
            off = _off_palette(bg, palette)
            metrics["bg_off_palette"] = off
            if off:
                issues.append(f"bg.png off-palette pixels: {off}")
            report = qc_image(folder / "bg.png", palette)
            issues.extend(f"bg.png: {item}" for item in report["issues"] if item not in issues)

    if (folder / "fg.png").is_file() or "fg.png" in files:
        fg = _open_rgba(folder / "fg.png", issues, "fg.png")
        if fg is not None:
            _check_size(fg, MASTER, "fg.png", issues)
            semi, _ = _alpha_metrics(fg)
            if semi:
                issues.append(f"fg.png semi-transparent pixels: {semi}")
            if palette is not None:
                off = _off_palette(fg, palette)
                if off:
                    issues.append(f"fg.png off-palette pixels: {off}")

    for layer in layers:
        if not isinstance(layer, dict) or not layer.get("file"):
            issues.append("layer missing file")
            continue
        name = layer["file"]
        if name in {"bg.png", "fg.png"}:
            continue
        extra = _open_rgba(folder / name, issues, name)
        if extra is not None and palette is not None:
            off = _off_palette(extra, palette)
            if off:
                issues.append(f"{name} off-palette pixels: {off}")

    occluders = data.get("occluders") or []
    if not isinstance(occluders, list):
        issues.append("occluders must be a list")
        occluders = []
    for occ in occluders:
        if not isinstance(occ, dict):
            issues.append("occluder must be an object")
            continue
        name = occ.get("file")
        if not name or not (folder / str(name)).is_file():
            issues.append(f"missing occluder {name}")
        base_y = occ.get("base_y")
        if not isinstance(base_y, int) or not 0 <= base_y <= MASTER[1]:
            issues.append(f"occluder {name} base_y invalid")
        occ_img = folder / str(name)
        if occ_img.is_file() and palette is not None:
            arr = _open_rgba(occ_img, issues, str(name))
            if arr is not None:
                off = _off_palette(arr, palette)
                if off:
                    issues.append(f"{name} off-palette pixels: {off}")

    anchors = data.get("anchors") or {}
    if not isinstance(anchors, dict):
        issues.append("anchors must be an object")
        anchors = {}
    lane_names = set(lanes) if isinstance(lanes, dict) else set()
    for name, anchor in anchors.items():
        if not isinstance(anchor, dict):
            issues.append(f"anchor {name} must be an object")
            continue
        if anchor.get("lane") not in lane_names:
            issues.append(f"anchor {name} lane not in lanes")
        x_value = anchor.get("x")
        if not isinstance(x_value, int) or (
            isinstance(walk_x, list) and len(walk_x) == 2 and not walk_x[0] <= x_value <= walk_x[1]
        ):
            issues.append(f"anchor {name} x outside walk_x")

    states = data.get("states") or {}
    if not isinstance(states, dict):
        issues.append("states must be an object")
        states = {}
    for key, spec in states.items():
        if not isinstance(spec, dict):
            issues.append(f"state {key} must be an object")
            continue
        values = spec.get("values") or {}
        if not isinstance(values, dict):
            issues.append(f"state {key} values must be an object")
            continue
        for value_name, payload in values.items():
            if payload is None:
                continue
            if not isinstance(payload, dict) or not payload.get("file"):
                issues.append(f"state {key}.{value_name} missing file")
                continue
            state_path = folder / str(payload["file"])
            if not state_path.is_file():
                issues.append(f"missing state layer {payload['file']}")
            elif palette is not None:
                arr = _open_rgba(state_path, issues, payload["file"])
                if arr is not None:
                    off = _off_palette(arr, palette)
                    if off:
                        issues.append(f"{payload['file']} off-palette pixels: {off}")

    _require_source(folder, issues)
    if contact_sheet is not None and bg is not None:
        Image.fromarray(bg, "RGBA").save(contact_sheet)
        metrics["contact_sheet"] = str(contact_sheet)
    return _result(issues, metrics)


def _cell(sheet: np.ndarray, row: int, frame: int, cell: tuple[int, int]) -> np.ndarray:
    width, height = cell
    top = row * height
    left = frame * width
    return sheet[top:top + height, left:left + width]


def _opaque_bbox(cell: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(cell[..., 3] == 255)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _silhouette(cell: np.ndarray) -> np.ndarray:
    return cell[..., 3] == 255


def _has_outline(cell: np.ndarray, outline: tuple[int, int, int] | None) -> bool:
    mask = _silhouette(cell)
    if not mask.any():
        return False
    padded = np.pad(mask, 1, constant_values=False)
    edge = mask & ~(
        padded[0:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, 0:-2] & padded[1:-1, 2:]
    )
    if not edge.any():
        return False
    if outline is None:
        return True
    rgb = cell[edge, :3]
    return bool((rgb == np.array(outline, dtype=np.uint8)).all(axis=1).any())


def qc_character(char_dir, *, contact_sheet: Path | None = None) -> dict:
    issues: list[str] = []
    metrics: dict = {
        "cell": None, "foot": None, "foot_drift_px": None, "measured_height_px": None,
        "contour_consistency": None,
    }
    folder = Path(char_dir)
    data = _load_json(folder / "character.json", issues, "character.json")
    if data is None:
        return _result(issues, metrics)
    if data.get("schema_version") != 1:
        issues.append("schema_version must be 1")
    if not data.get("char_id"):
        issues.append("missing char_id")
    cell = data.get("cell")
    foot = data.get("foot")
    if cell != [48, 64]:
        issues.append("cell must be [48, 64]")
    else:
        metrics["cell"] = cell
    if foot != [24, 60]:
        issues.append("foot must be [24, 60]")
    else:
        metrics["foot"] = foot
    persona = data.get("persona") if isinstance(data.get("persona"), dict) else {}
    age = str(persona.get("age") or "adult")
    height_bounds = {"child": (38, 44), "teen": (46, 52)}.get(age, ADULT_HEIGHT)
    height_px = data.get("height_px")
    if not isinstance(height_px, int) or not height_bounds[0] <= height_px <= height_bounds[1]:
        issues.append(f"height_px must be {height_bounds[0]}-{height_bounds[1]} for {age}")
    actions = data.get("actions")
    if not isinstance(actions, dict):
        issues.append("actions must be an object")
        actions = {}
    for name in REQUIRED_ACTIONS:
        if name not in actions:
            issues.append(f"missing action {name}")
    walk = actions.get("walk") if isinstance(actions.get("walk"), dict) else {}
    if not isinstance(walk.get("stride_px"), int) or walk.get("stride_px") <= 0:
        issues.append("walk.stride_px must be a positive int")

    sheet = _open_rgba(folder / "sheet.png", issues, "sheet.png")
    cell_w, cell_h = 48, 64
    palette = None
    character_palette = PALETTES / "character.json"
    if character_palette.is_file():
        try:
            palette = load_palette(character_palette)
        except (OSError, ValueError) as error:
            issues.append(f"character palette: {error}")

    if sheet is not None:
        height, width = sheet.shape[:2]
        metrics["sheet_size"] = [width, height]
        max_frames = 1
        max_row = 0
        for spec in actions.values():
            if isinstance(spec, dict):
                max_frames = max(max_frames, int(spec.get("frames") or 1))
                max_row = max(max_row, int(spec.get("row") or 0))
        if width < max_frames * cell_w:
            issues.append(f"sheet width {width} < {max_frames * cell_w}")
        if height < (max_row + 1) * cell_h:
            issues.append(f"sheet height {height} < {(max_row + 1) * cell_h}")
        semi, _ = _alpha_metrics(sheet)
        metrics["semi_transparent"] = semi
        if semi:
            issues.append(f"sheet semi-transparent pixels: {semi}")
        if palette is not None:
            off = _off_palette(sheet, palette)
            metrics["off_palette"] = off
            if off:
                issues.append(f"sheet off-palette pixels: {off}")

        outline = None
        if palette is not None:
            try:
                outline = palette.role("outline")[:3]
            except KeyError:
                outline = palette.colors[0]
        drifts = []
        heights = []
        ious = []
        tiles = []
        for name in REQUIRED_ACTIONS:
            spec = actions.get(name)
            if not isinstance(spec, dict):
                continue
            row = int(spec.get("row") or 0)
            frames = int(spec.get("frames") or 1)
            previous = None
            for frame in range(frames):
                tile = _cell(sheet, row, frame, (cell_w, cell_h))
                if tile.shape[0] != cell_h or tile.shape[1] != cell_w:
                    issues.append(f"{name} frame {frame} truncated")
                    continue
                bbox = _opaque_bbox(tile)
                if bbox is None:
                    issues.append(f"{name} frame {frame} empty")
                    continue
                _x0, y0, _x1, y1 = bbox
                if name in FOOT_ACTIONS:
                    drifts.append(abs(y1 - 60))
                    if y1 != 60:
                        issues.append(f"{name} frame {frame} foot row {y1} != 60")
                if name == "idle" and frame == 0:
                    heights.append(y1 - y0 + 1)
                if not _has_outline(tile, outline):
                    issues.append(f"{name} frame {frame} missing 1px outline")
                mask = _silhouette(tile)
                if previous is not None:
                    union = np.logical_or(previous, mask)
                    inter = np.logical_and(previous, mask)
                    if union.any():
                        ious.append(float(inter.sum() / union.sum()))
                previous = mask
                tiles.append(tile)
        metrics["foot_drift_px"] = int(max(drifts) if drifts else 0)
        measured = int(heights[0]) if heights else None
        metrics["measured_height_px"] = measured
        if measured is not None and not height_bounds[0] <= measured <= height_bounds[1]:
            issues.append(f"measured height {measured}px outside {height_bounds[0]}-{height_bounds[1]}")
        metrics["contour_consistency"] = round(float(np.mean(ious)), 4) if ious else 1.0
        if contact_sheet is not None and tiles:
            cols = min(len(tiles), 8)
            rows = (len(tiles) + cols - 1) // cols
            sheet_img = Image.new("RGBA", (cols * cell_w, rows * cell_h), (0, 0, 0, 0))
            for index, tile in enumerate(tiles):
                sheet_img.paste(Image.fromarray(tile, "RGBA"), ((index % cols) * cell_w, (index // cols) * cell_h))
            sheet_img.save(contact_sheet)
            metrics["contact_sheet"] = str(contact_sheet)

    _require_source(folder, issues)
    return _result(issues, metrics)


def qc_prop(prop_dir, *, contact_sheet: Path | None = None) -> dict:
    issues: list[str] = []
    metrics: dict = {"cell": None, "states": []}
    folder = Path(prop_dir)
    data = _load_json(folder / "prop.json", issues, "prop.json")
    if data is None:
        return _result(issues, metrics)
    if data.get("schema_version") != 1:
        issues.append("schema_version must be 1")
    if not data.get("prop_id"):
        issues.append("missing prop_id")
    cell = data.get("cell")
    if not (isinstance(cell, list) and len(cell) == 2 and all(isinstance(part, int) and part > 0 for part in cell)):
        issues.append("cell must be [w, h] of positive ints")
        cell = [1, 1]
    else:
        metrics["cell"] = cell
    foot = data.get("foot")
    if not (isinstance(foot, list) and len(foot) == 2 and all(isinstance(part, int) for part in foot)):
        issues.append("foot must be [x, y]")
    elif not (0 <= foot[0] < cell[0] and 0 <= foot[1] < cell[1]):
        issues.append("foot outside cell")
    states = data.get("states")
    if not isinstance(states, dict) or not states:
        issues.append("states must be a non-empty object")
        states = {}
    metrics["states"] = list(states.keys())
    cell_w, cell_h = int(cell[0]), int(cell[1])
    sheet = _open_rgba(folder / "sheet.png", issues, "sheet.png")
    palette = None
    character_palette = PALETTES / "character.json"
    if character_palette.is_file():
        try:
            palette = load_palette(character_palette)
        except (OSError, ValueError) as error:
            issues.append(f"character palette: {error}")
    if sheet is not None:
        height, width = sheet.shape[:2]
        metrics["sheet_size"] = [width, height]
        max_frames = 1
        max_row = 0
        for spec in states.values():
            if not isinstance(spec, dict):
                issues.append("state spec must be an object")
                continue
            max_frames = max(max_frames, int(spec.get("frames") or 1))
            max_row = max(max_row, int(spec.get("row") or 0))
            if int(spec.get("frames") or 1) < 1:
                issues.append("state frames must be >= 1")
        if width < max_frames * cell_w or height < (max_row + 1) * cell_h:
            issues.append(f"sheet {width}x{height} too small for grid {cell_w}x{cell_h}")
        if width % cell_w or height % cell_h:
            issues.append("sheet size must be a multiple of the cell")
        semi, _ = _alpha_metrics(sheet)
        if semi:
            issues.append(f"sheet semi-transparent pixels: {semi}")
        if palette is not None:
            off = _off_palette(sheet, palette)
            metrics["off_palette"] = off
            if off:
                issues.append(f"sheet off-palette pixels: {off}")
        if contact_sheet is not None:
            Image.fromarray(sheet, "RGBA").save(contact_sheet)
            metrics["contact_sheet"] = str(contact_sheet)
    _require_source(folder, issues)
    return _result(issues, metrics)


def _block_purity(frame: np.ndarray, scale: int, top_ratio: float = SUBTITLE_TOP_RATIO) -> float:
    """Fraction of scale×scale tiles whose dominant color covers at least GRID_PURITY_MIN of the tile.

    Only the top ``top_ratio`` of the frame is scored so burned-in captions (bottom 28%) do not fail
    a nearest-neighbor upscale that is otherwise clean.
    """
    height, width = frame.shape[:2]
    usable = int(height * top_ratio)
    usable -= usable % scale
    usable_w = width - (width % scale)
    if usable < scale or usable_w < scale:
        return 0.0
    region = np.asarray(frame[:usable, :usable_w])
    if region.ndim == 2:
        region = region[..., None]
    channels = region.shape[-1]
    reshaped = region.reshape(usable // scale, scale, usable_w // scale, scale, channels)
    blocks = reshaped.transpose(0, 2, 1, 3, 4).reshape(-1, scale * scale, channels)
    packed = (
        blocks[..., 0].astype(np.uint32) << 16
        | blocks[..., min(1, channels - 1)].astype(np.uint32) << 8
        | blocks[..., min(2, channels - 1)].astype(np.uint32)
    )
    # Per-block mode frequency / (scale*scale); a tile is clean if the mode holds 90% of pixels.
    area = scale * scale
    scores = np.empty(packed.shape[0], dtype=np.float64)
    for index, tile in enumerate(packed):
        _unique, counts = np.unique(tile, return_counts=True)
        scores[index] = float(counts.max()) / area
    return float((scores >= GRID_PURITY_MIN).mean()) if len(scores) else 0.0


def _motion_ratio(prev: np.ndarray, curr: np.ndarray, top_ratio: float = SUBTITLE_TOP_RATIO) -> float:
    height = prev.shape[0]
    usable = max(1, int(height * top_ratio))
    a = prev[:usable]
    b = curr[:usable]
    changed = np.any(a != b, axis=-1) if a.ndim == 3 else a != b
    return float(changed.mean())


def qc_video(video_path, scale) -> dict:
    issues: list[str] = []
    metrics: dict = {
        "frames": 0, "size": None, "scale": None, "grid_purity": None, "motion_ratio": None, "fps": None,
    }
    try:
        scale_i = int(scale)
    except (TypeError, ValueError):
        issues.append("scale must be a positive int")
        return _result(issues, metrics)
    if scale_i < 1:
        issues.append("scale must be a positive int")
        return _result(issues, metrics)
    metrics["scale"] = scale_i
    try:
        import cv2
    except ImportError:
        issues.append("opencv-python is required for qc_video")
        return _result(issues, metrics)

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        issues.append(f"unreadable video: {video_path}")
        return _result(issues, metrics)
    fps = capture.get(cv2.CAP_PROP_FPS) or 0
    metrics["fps"] = float(fps)
    frames = []
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        frames.append(frame)
        if len(frames) >= 120:
            step = max(1, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0) // 24)
            # Keep a bound; remaining frames are sampled by skipping in this loop.
            if step > 1:
                for _ in range(step - 1):
                    if not capture.grab():
                        break
    capture.release()
    if not frames:
        issues.append("video has no frames")
        return _result(issues, metrics)
    height, width = frames[0].shape[:2]
    metrics["frames"] = len(frames)
    metrics["size"] = [width, height]
    if width % scale_i or height % scale_i:
        issues.append(f"size {width}x{height} not divisible by scale {scale_i}")
    purities = [_block_purity(frame, scale_i) for frame in frames]
    purity = float(np.mean(purities))
    metrics["grid_purity"] = round(purity, 4)
    if purity < GRID_PURITY_MIN:
        issues.append(f"nearest-neighbor grid purity {purity:.3f} < {GRID_PURITY_MIN}")
    motions = [_motion_ratio(frames[i], frames[i + 1]) for i in range(len(frames) - 1)]
    motion = float(np.mean(motions)) if motions else 0.0
    metrics["motion_ratio"] = round(motion, 6)
    return _result(issues, metrics)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("scene", "character", "prop", "image", "video"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--palette", default=None)
    parser.add_argument("--scale", type=int, default=6)
    parser.add_argument("--contact-sheet", type=Path, default=None)
    arguments = parser.parse_args(argv)
    kind = arguments.kind
    path = arguments.path
    if kind == "image":
        report = qc_image(path, arguments.palette)
    elif kind == "scene":
        report = qc_scene(path, contact_sheet=arguments.contact_sheet)
    elif kind == "character":
        report = qc_character(path, contact_sheet=arguments.contact_sheet)
    elif kind == "prop":
        report = qc_prop(path, contact_sheet=arguments.contact_sheet)
    else:
        report = qc_video(path, arguments.scale)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
