#!/usr/bin/env python3
"""Quantifiable QC for pixel scenes, characters, props, stills, and scaled video."""

from __future__ import annotations

import argparse
import json
import shutil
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
FOOT_ACTIONS = ("idle", "walk", "reach", "use", "react", "talk", "phone", "drink", "wave", "sad", "run")
LANES = ("far", "mid", "near")
SOURCE_KEYS = (
    "origin", "provider", "model", "prompt", "seed", "cost_usd", "license",
    "author", "source_url", "input_hash", "created_at",
)
GRID_PURITY_MIN = 0.90
SUBTITLE_TOP_RATIO = 0.72
CHAR_CELL = (72, 96)
CHAR_FOOT = (36, 95)
CINEMATIC_CELL = (64, 96)
CINEMATIC_FOOT = (32, 92)
# Adult cinematic sprites may include a short plume; the bare body stays shorter.
CINEMATIC_ADULT_HEIGHT = (64, 84)
CHILD_HEIGHT = (65, 71)
TEEN_HEIGHT = (77, 83)
ADULT_HEIGHT = (88, 92)
CINEMATIC_GUN_ACTIONS = ("aim", "shoot", "aim_rifle", "shoot_rifle", "reload", "draw_weapon")
CINEMATIC_DRIFT_ACTIONS = (
    "idle", "alert_idle", "walk", "walk_start", "walk_stop", "run", "run_stop", "probe_step",
)
KNOWN_ERAS = ("ming_1644", "post_apoc", "modern", "universal")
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
    scene_size = MASTER
    if (
        isinstance(size, list)
        and len(size) == 2
        and size[1] in (MASTER[1], 360)
        and size[0] in (MASTER[0], 480, 640)
    ):
        scene_size = (int(size[0]), int(size[1]))
        metrics["size"] = size
    else:
        issues.append(f"size must be {[MASTER[0], MASTER[1]]}")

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
            and 0 <= walk_x[0] < walk_x[1] <= scene_size[0]):
        issues.append(f"walk_x must be [lo, hi] within 0..{scene_size[0]}")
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
        _check_size(bg, scene_size, "bg.png", issues)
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
            _check_size(fg, scene_size, "fg.png", issues)
            semi, _ = _alpha_metrics(fg)
            if semi:
                issues.append(f"fg.png semi-transparent pixels: {semi}")
            if palette is not None:
                off = _off_palette(fg, palette)
                if off:
                    issues.append(f"fg.png off-palette pixels: {off}")

    for p_layer in data.get("parallax_layers") or []:
        if not isinstance(p_layer, dict) or not p_layer.get("file"):
            issues.append("parallax layer missing file")
            continue
        pname = str(p_layer["file"])
        p_arr = _open_rgba(folder / pname, issues, pname)
        if p_arr is not None:
            semi, _ = _alpha_metrics(p_arr)
            if semi:
                issues.append(f"{pname} semi-transparent pixels: {semi}")
            if palette is not None:
                off = _off_palette(p_arr, palette)
                if off:
                    issues.append(f"{pname} off-palette pixels: {off}")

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
    legacy = cell == [48, 64]
    lpc = cell == [64, 64]
    lpc_tall = cell == [64, 76]
    cinematic = cell == [CINEMATIC_CELL[0], CINEMATIC_CELL[1]]
    moto = cell == [96, 64]
    if moto:
        cell_w, cell_h = 96, 64
        foot_x, foot_y = 48, 60
    elif lpc_tall:
        cell_w, cell_h = 64, 76
        foot_x, foot_y = 32, 72
    elif cinematic:
        cell_w, cell_h = CINEMATIC_CELL
        foot_x, foot_y = CINEMATIC_FOOT
    elif lpc:
        cell_w, cell_h = 64, 64
        foot_x, foot_y = 32, 60
    elif legacy:
        cell_w, cell_h = 48, 64
        foot_x, foot_y = 24, 60
    else:
        cell_w, cell_h = CHAR_CELL
        foot_x, foot_y = CHAR_FOOT
    if cell != [cell_w, cell_h]:
        issues.append(
            "cell must be [72, 96], [64, 96], [64, 76], [64, 64], [96, 64], or legacy [48, 64]"
        )
    else:
        metrics["cell"] = cell
    if foot != [foot_x, foot_y]:
        issues.append(f"foot must be [{foot_x}, {foot_y}]")
    else:
        metrics["foot"] = foot
    persona = data.get("persona") if isinstance(data.get("persona"), dict) else {}
    age = str(persona.get("age") or "adult")
    if moto:
        height_bounds = (36, 58)
    elif cinematic:
        height_bounds = {"child": (48, 64), "teen": (64, 74)}.get(age, CINEMATIC_ADULT_HEIGHT)
    elif lpc_tall:
        height_bounds = {"child": (42, 54), "teen": (48, 60)}.get(age, (48, 68))
    elif lpc:
        height_bounds = {"child": (38, 48), "teen": (44, 54)}.get(age, (48, 60))
    elif legacy:
        height_bounds = {"child": (38, 44), "teen": (46, 52)}.get(age, (52, 56))
    else:
        height_bounds = {"child": CHILD_HEIGHT, "teen": TEEN_HEIGHT}.get(age, ADULT_HEIGHT)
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
    palette = None
    character_palette = folder / "palette.json"
    if not character_palette.is_file():
        character_palette = PALETTES / "character.json"
    if character_palette.is_file():
        try:
            palette = load_palette(character_palette)
        except (OSError, ValueError) as error:
            issues.append(f"character palette: {error}")

    if sheet is not None:
        height, width = sheet.shape[:2]
        metrics["sheet_size"] = [width, height]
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
        for name, spec in actions.items():
            if not isinstance(spec, dict):
                issues.append(f"{name} must be an object")
                continue
            frames = spec.get("frames")
            if type(frames) is not int or frames < 1 or frames * cell_w > width:
                issues.append(f"{name} frame count is outside the sheet")
                continue
            directions = spec.get("directions")
            if directions is None:
                directions = {"front": spec}
            elif not isinstance(directions, dict) or set(directions) != {"front", "side", "back"}:
                issues.append(f"{name} directions must contain front, side, back")
                continue
            for view, variant in directions.items():
                label = f"{name}.{view}"
                row = variant.get("row") if isinstance(variant, dict) else None
                if type(row) is not int or row < 0 or (row + 1) * cell_h > height:
                    issues.append(f"{label} row is outside the sheet")
                    continue
                hands = variant.get("hand")
                if hands is not None and (
                    not isinstance(hands, list) or len(hands) != frames
                    or any(not isinstance(point, list) or len(point) != 2
                           or any(type(value) is not int or not 0 <= value < limit
                                  for value, limit in zip(point, (cell_w, cell_h)))
                           for point in hands)
                ):
                    issues.append(f"{label} hands must be one in-cell point per frame")
                    hands = None
                previous = None
                for frame in range(frames):
                    tile = _cell(sheet, row, frame, (cell_w, cell_h))
                    bbox = _opaque_bbox(tile)
                    if bbox is None:
                        issues.append(f"{label} frame {frame} empty")
                        continue
                    _, y0, _, y1 = bbox
                    mask = _silhouette(tile)
                    if name in FOOT_ACTIONS:
                        drifts.append(abs(y1 - foot_y))
                        if y1 != foot_y:
                            issues.append(f"{label} frame {frame} foot row {y1} != {foot_y}")
                    if "directions" in spec and hands is not None:
                        hx, hy = hands[frame]
                        if not mask[hy, hx]:
                            issues.append(f"{label} frame {frame} hand anchor is transparent")
                    if name == "idle" and frame == 0:
                        measured_view = y1 - y0 + 1
                        heights.append(measured_view)
                        if not height_bounds[0] <= measured_view <= height_bounds[1]:
                            issues.append(f"{label} measured height {measured_view}px outside {height_bounds[0]}-{height_bounds[1]}")
                    if not _has_outline(tile, outline):
                        issues.append(f"{label} frame {frame} missing 1px outline")
                    if previous is not None:
                        union = np.logical_or(previous, mask)
                        inter = np.logical_and(previous, mask)
                        ious.append(float(inter.sum() / union.sum()))
                    previous = mask
                    if contact_sheet is not None:
                        tiles.append(tile)
        metrics["foot_drift_px"] = int(max(drifts) if drifts else 0)
        measured = int(heights[0]) if heights else None
        metrics["measured_height_px"] = measured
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


def qc_cutout_clean(image_path: str | Path | Image.Image, *, max_bottom_width_ratio: float = 0.60, check_detached_top: bool = False) -> dict:
    """Verify a transparent cutout sprite has no flat bottom ground plank or detached top background clutter."""
    issues: list[str] = []
    if isinstance(image_path, (str, Path)):
        rgba = _open_rgba(Path(image_path), issues, "cutout")
        if rgba is None:
            return _result(issues, {})
    else:
        rgba = np.asarray(image_path.convert("RGBA"))
    opaque = rgba[..., 3] == 255
    ys, xs = np.nonzero(opaque)
    if not len(ys):
        return _result(["empty cutout sprite"], {})
    bbox_w = int(xs.max() - xs.min() + 1)
    y_max = int(ys.max())
    bot_ratio = float(np.count_nonzero(opaque[y_max])) / float(max(1, bbox_w))
    if bot_ratio > max_bottom_width_ratio:
        issues.append(f"bottom contact slab too wide ({bot_ratio:.2f} > {max_bottom_width_ratio:.2f})")
    detached_components = 0
    if check_detached_top:
        try:
            import cv2
            n_lbl, _lbl, _st, _ = cv2.connectedComponentsWithStats(opaque.astype(np.uint8))
            detached_components = max(0, int(n_lbl) - 2)
            if detached_components > 0:
                issues.append(f"found {detached_components} detached cutout blobs")
        except ImportError:
            pass
    return _result(issues, {"bbox_w": bbox_w, "bottom_ratio": round(bot_ratio, 3), "detached": detached_components})


def qc_car_roof_enclosed(cockpit_png) -> dict:
    """Car cockpit roof must be closed: output rows y=0..3 are fully opaque headliner."""
    issues: list[str] = []
    if isinstance(cockpit_png, (str, Path)):
        rgba = _open_rgba(Path(cockpit_png), issues, "cockpit")
        if rgba is None:
            return _result(issues, {})
    else:
        rgba = np.asarray(cockpit_png.convert("RGBA"))
    alpha = rgba[..., 3]
    if alpha.shape[0] < 4 or alpha.shape[1] < 1:
        issues.append(f"cockpit is {alpha.shape[1]}x{alpha.shape[0]}, need at least 4 rows")
        return _result(issues, {"top4_opaque": 0.0})
    band = alpha[:4]
    opaque = float((band == 255).mean())
    clear = float((band == 0).mean())
    metrics = {"top4_opaque": round(opaque, 4), "top4_clear": round(clear, 4), "rows": 4}
    if opaque < 1.0:
        issues.append(f"roof not enclosed: rows y=0..3 opaque {opaque:.3f} < 1")
    return _result(issues, metrics)


def qc_driver_hands(
    hands_image,
    grips: list[tuple[float, float]],
    inner_center: tuple[float, float],
    inner_axes: tuple[float, float],
    *,
    neighborhood: int = 7,
    min_hits: int = 6,
    hole_scale: float = 0.88,
) -> dict:
    """Glove pixels must overlap both rim grips and stay out of the wheel opening."""
    issues: list[str] = []
    if isinstance(hands_image, (str, Path)):
        rgba = _open_rgba(Path(hands_image), issues, "hands")
        if rgba is None:
            return _result(issues, {})
    else:
        rgba = np.asarray(hands_image.convert("RGBA"))
    opaque = rgba[..., 3] == 255
    height, width = opaque.shape
    hits = []
    for gx, gy in grips:
        x0 = max(0, int(round(gx)) - neighborhood)
        x1 = min(width, int(round(gx)) + neighborhood + 1)
        y0 = max(0, int(round(gy)) - neighborhood)
        y1 = min(height, int(round(gy)) + neighborhood + 1)
        count = int(opaque[y0:y1, x0:x1].sum()) if x1 > x0 and y1 > y0 else 0
        hits.append(count)
        if count < min_hits:
            issues.append(f"grip ({gx:.1f},{gy:.1f}) has {count} hand pixels < {min_hits}")
    yy, xx = np.mgrid[0:height, 0:width]
    ix, iy = inner_axes
    cx, cy = inner_center
    if ix > 1 and iy > 1:
        hole = ((xx - cx) / (ix * hole_scale)) ** 2 + ((yy - cy) / (iy * hole_scale)) ** 2 <= 1.0
        leaked = int((opaque & hole).sum())
        if leaked:
            issues.append(f"hands draw inside the glass hole ({leaked} px)")
    else:
        leaked = 0
    return _result(issues, {"grip_hits": hits, "hole_px": leaked})


def qc_symmetry(image_or_path) -> float:
    """Return left-right silhouette IoU (0.0..1.0) around the sprite bounding box's horizontal center."""
    if isinstance(image_or_path, (str, Path)):
        rgba = _open_rgba(Path(image_or_path), [], "sym")
        if rgba is None:
            return 0.0
    else:
        rgba = np.asarray(image_or_path.convert("RGBA"))
    opaque = rgba[..., 3] >= 128
    ys, xs = np.nonzero(opaque)
    if not len(xs):
        return 0.0
    crop = opaque[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
    flipped = crop[:, ::-1]
    union = int(np.count_nonzero(crop | flipped))
    if union == 0:
        return 0.0
    return float(np.count_nonzero(crop & flipped)) / float(union)


def _connected_components_areas(mask: np.ndarray) -> tuple[int, list[int], np.ndarray]:
    """Return (component_count, list_of_areas, label_map) for a boolean 2D mask."""
    u8 = mask.astype(np.uint8)
    try:
        import cv2
        n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(u8, connectivity=8)
        areas = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, n_lbl)]
        return max(0, int(n_lbl) - 1), areas, labels
    except ImportError:
        h, w = mask.shape
        labels = np.zeros((h, w), dtype=np.int32)
        areas: list[int] = []
        cid = 0
        for y in range(h):
            for x in range(w):
                if not mask[y, x] or labels[y, x] != 0:
                    continue
                cid += 1
                stack = [(y, x)]
                labels[y, x] = cid
                area = 0
                while stack:
                    cy, cx = stack.pop()
                    area += 1
                    for ny in range(max(0, cy - 1), min(h, cy + 2)):
                        for nx in range(max(0, cx - 1), min(w, cx + 2)):
                            if mask[ny, nx] and labels[ny, nx] == 0:
                                labels[ny, nx] = cid
                                stack.append((ny, nx))
                areas.append(area)
        return cid, areas, labels


def qc_moto_cockpit_open_sky(
    cockpit_png,
    horizon_y: int,
    *,
    min_top_sky_clear: float = 0.65,
    min_horizon_y: int = 40,
    max_horizon_y: int = 85,
    max_corner_opaque_ratio: float = 0.15,
    max_corner_blob_px: int = 300,
    max_corner_edge_blob_px: int = 120,
) -> dict:
    """Verify a motorcycle FPV cockpit leaves clean open sky above the bars with no corner blobs."""
    issues: list[str] = []
    if isinstance(cockpit_png, (str, Path)):
        rgba = _open_rgba(Path(cockpit_png), issues, "cockpit")
        if rgba is None:
            return _result(issues, {})
    else:
        rgba = np.asarray(cockpit_png.convert("RGBA"))
    alpha = rgba[..., 3]
    height, width = alpha.shape
    hy = int(round(float(horizon_y)))
    if not (min_horizon_y <= hy <= max_horizon_y):
        issues.append(f"horizon_y {hy} outside [{min_horizon_y}, {max_horizon_y}]")

    sky_end = min(height, max(48, hy))
    top_sky_clear = float((alpha[:sky_end] == 0).mean()) if sky_end > 0 and width > 0 else 0.0
    if top_sky_clear < min_top_sky_clear:
        issues.append(f"upper open-sky y=0..{sky_end} transparent {top_sky_clear:.3f} < {min_top_sky_clear:.2f}")

    corner_h = min(height, 45)
    corner_w = max(1, width // 4)
    corner_metrics: dict[str, float | int] = {}
    for side, sl, outer_col in (
        ("left", slice(0, corner_w), 0),
        ("right", slice(width - corner_w, width), corner_w - 1),
    ):
        sub = alpha[:corner_h, sl] > 0
        opaque_ratio = float(sub.mean()) if sub.size else 0.0
        _n, areas, labels = _connected_components_areas(sub)
        max_blob = max(areas) if areas else 0
        edge_ids = set(np.unique(labels[0, :]).tolist()) | set(np.unique(labels[:, outer_col]).tolist())
        edge_ids.discard(0)
        edge_blob = max((areas[i - 1] for i in edge_ids), default=0)
        corner_metrics[f"{side}_corner_opaque"] = round(opaque_ratio, 4)
        corner_metrics[f"{side}_corner_max_blob"] = int(max_blob)
        corner_metrics[f"{side}_corner_edge_blob"] = int(edge_blob)
        if opaque_ratio > max_corner_opaque_ratio:
            issues.append(f"{side} top corner y=0..{corner_h} opaque {opaque_ratio:.3f} > {max_corner_opaque_ratio:.2f}")
        if max_blob > max_corner_blob_px:
            issues.append(f"{side} top corner contains solid blob ({max_blob} px > {max_corner_blob_px})")
        if edge_blob > max_corner_edge_blob_px:
            issues.append(f"{side} top corner has frame-edge background residue ({edge_blob} px > {max_corner_edge_blob_px})")

    metrics = {
        "horizon_y": hy,
        "sky_end_y": int(sky_end),
        "top_sky_clear": round(top_sky_clear, 4),
        **corner_metrics,
    }
    return _result(issues, metrics)


def qc_rear_single_helmet(
    rear_img,
    *,
    max_centroid_dx: float = 3.0,
    min_symmetry: float = 0.85,
    max_tilt_deg: float = 2.0,
) -> dict:
    """Verify rear-chase motorcycle has strictly ONE centered helmet, high symmetry, and upright tilt."""
    issues: list[str] = []
    if isinstance(rear_img, (str, Path)):
        rgba = _open_rgba(Path(rear_img), issues, "rear")
        if rgba is None:
            return _result(issues, {})
    else:
        rgba = np.asarray(rear_img.convert("RGBA"))
    opaque = rgba[..., 3] >= 128
    ys, xs = np.nonzero(opaque)
    if len(xs) < 16:
        return _result(["empty rear motorcycle sprite"], {})

    top, bot = int(ys.min()), int(ys.max())
    span_h = bot - top + 1
    helmet_h = max(3, int(round(span_h * 0.18)))
    crown_h = max(2, int(round(span_h * 0.09)))
    helmet_band = opaque[top:min(opaque.shape[0], top + helmet_h), :]
    crown_band = opaque[top:min(opaque.shape[0], top + crown_h), :]

    helmet_components, _h_areas, _ = _connected_components_areas(helmet_band)
    crown_components, _c_areas, _ = _connected_components_areas(crown_band)

    col_counts = helmet_band.sum(axis=0).astype(np.int32)
    nz = np.nonzero(col_counts > 0)[0]
    if len(nz) == 0:
        return _result(["empty helmet band"], {})
    active = col_counts > 0
    x_runs = int(np.count_nonzero(active & ~np.pad(active[:-1], (1, 0), constant_values=False)))
    profile = col_counts[int(nz.min()):int(nz.max()) + 1]
    prefix_max = np.maximum.accumulate(profile)
    suffix_max = np.maximum.accumulate(profile[::-1])[::-1]
    valley_depth = int(np.max(np.minimum(prefix_max, suffix_max) - profile))

    if helmet_components != 1:
        issues.append(f"helmet band has {helmet_components} connected components (expected 1)")
    if crown_components != 1:
        issues.append(f"helmet crown has {crown_components} connected components (expected 1, possible twin-head)")
    if x_runs != 1:
        issues.append(f"helmet horizontal projection has {x_runs} runs (expected 1)")
    if valley_depth >= 2:
        issues.append(f"helmet horizontal projection is multimodal (valley depth {valley_depth} >= 2, possible twin-head)")

    _hb_ys, hb_xs = np.nonzero(helmet_band)
    helmet_x = float(hb_xs.mean())
    tire_band = ys >= bot - max(2, int(round(span_h * 0.06)))
    tire_x = float(xs[tire_band].mean())
    centroid_dx = abs(helmet_x - tire_x)
    if centroid_dx > max_centroid_dx:
        issues.append(f"helmet centroid x={helmet_x:.2f} deviates {centroid_dx:.2f}px from tire center x={tire_x:.2f} (> {max_centroid_dx:.1f}px)")

    sym = qc_symmetry(Image.fromarray(rgba, "RGBA"))
    if sym < min_symmetry:
        issues.append(f"symmetry {sym:.3f} < {min_symmetry:.2f}")

    centered = np.stack([xs.astype(np.float64) - xs.mean(), ys.astype(np.float64) - ys.mean()])
    vals, vecs = np.linalg.eigh(np.cov(centered))
    vx, vy = vecs[:, int(np.argmax(vals))]
    if vy > 0:
        vx, vy = -vx, -vy
    tilt_deg = float(np.degrees(np.arctan2(float(vx), float(-vy))))
    if abs(tilt_deg) >= max_tilt_deg:
        issues.append(f"vertical tilt {tilt_deg:.2f} deg exceeds ±{max_tilt_deg:.1f} deg")

    metrics = {
        "helmet_components": int(helmet_components),
        "crown_components": int(crown_components),
        "x_runs": int(x_runs),
        "valley_depth": int(valley_depth),
        "helmet_x": round(helmet_x, 2),
        "tire_x": round(tire_x, 2),
        "centroid_dx": round(centroid_dx, 2),
        "symmetry": round(sym, 4),
        "tilt_deg": round(tilt_deg, 3),
    }
    return _result(issues, metrics)


def _core_run_width(row: np.ndarray, cx: int) -> int:
    """Width of the opaque run closest to ``cx`` (the torso column, not a side pack)."""
    xs = np.flatnonzero(row)
    if len(xs) == 0:
        return 0
    splits = np.where(np.diff(xs) > 1)[0]
    starts = np.concatenate(([xs[0]], xs[splits + 1]))
    ends = np.concatenate((xs[splits], [xs[-1]]))
    best = 0
    best_d = 10 ** 9
    for start, end in zip(starts, ends):
        if start <= cx <= end:
            return int(end - start + 1)
        dist = min(abs(int(cx) - int(start)), abs(int(cx) - int(end)))
        if dist < best_d:
            best_d = dist
            best = int(end - start + 1)
    return best


def measure_head_body(cell: np.ndarray) -> dict | None:
    """Measure plume-excluded body height, head height, and head-to-body ratio.

    A thin crest or tuft (core width <= 4) above the skull is ignored. The head
    ends at the neck, the narrowest central run in the upper quarter of the body.
    """
    if cell.ndim != 3 or cell.shape[2] < 4:
        return None
    mask = cell[..., 3] == 255
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return None
    y0 = int(ys.min())
    y1 = int(ys.max())
    full_h = y1 - y0 + 1
    core = np.zeros(mask.shape[0], dtype=np.int16)
    # Anchor the column on the torso, so pauldrons and packs do not shift it.
    y_a = y0 + max(1, full_h // 3)
    y_b = y0 + max(y_a - y0 + 1, (2 * full_h) // 3)
    mid_xs = np.nonzero(mask[y_a:y_b + 1])[1] if y_b >= y_a else xs
    cx = int(np.median(mid_xs)) if len(mid_xs) else int(np.median(xs))
    for y in range(y0, y1 + 1):
        core[y] = _core_run_width(mask[y], cx)
    top = y0
    while top < y1 and int(core[top]) <= 4:
        top += 1
    body_h = y1 - top + 1
    if body_h < 8:
        return None
    lo = top + max(6, int(round(body_h * 0.10)))
    hi = top + max(8, int(round(body_h * 0.26)))
    hi = min(y1 - 1, hi)
    if hi <= lo:
        return None
    window = core[lo:hi + 1]
    neck = lo + int(np.argmin(window))
    head_h = int(neck - top)
    ratio = float(body_h) / float(head_h) if head_h > 0 else 99.0
    return {
        "body_height_px": int(body_h),
        "head_height_px": int(head_h),
        "head_body_ratio": round(ratio, 3),
        "full_height_px": int(full_h),
        "top": int(top),
        "neck": int(neck),
        "foot": int(y1),
        "cx": int(cx),
    }


def _anchor_on_sprite(mask: np.ndarray, x: int, y: int) -> bool:
    height, width = mask.shape
    if not (0 <= x < width and 0 <= y < height):
        return False
    y0, y1 = max(0, y - 1), min(height, y + 2)
    x0, x1 = max(0, x - 1), min(width, x + 2)
    return bool(mask[y0:y1, x0:x1].any())


def _parse_anchor_list(value, frames: int, cell_w: int, cell_h: int) -> list | None:
    if (
        not isinstance(value, list)
        or len(value) != frames
        or any(
            not isinstance(point, list)
            or len(point) != 2
            or any(type(coord) is not int or not 0 <= coord < limit for coord, limit in zip(point, (cell_w, cell_h)))
            for point in value
        )
    ):
        return None
    return value


def qc_cinematic_character(char_dir: Path) -> dict:
    """Strict QC for Stage 7 adult 64×96 cinematic character packs."""
    issues: list[str] = []
    metrics: dict = {
        "cell": None,
        "foot": None,
        "body_height_px": None,
        "head_height_px": None,
        "head_body_ratio": None,
        "full_height_px": None,
        "foot_drift_px": None,
        "flicker_score": None,
        "min_iou": None,
        "palette_colors": None,
        "semi_transparent": None,
        "era": None,
        "action_count": None,
    }
    folder = Path(char_dir)
    data = _load_json(folder / "character.json", issues, "character.json")
    if data is None:
        return _result(issues, metrics)
    cell = data.get("cell")
    foot = data.get("foot")
    if cell != [CINEMATIC_CELL[0], CINEMATIC_CELL[1]]:
        issues.append("cell must be [64, 96]")
    else:
        metrics["cell"] = cell
    if foot != [CINEMATIC_FOOT[0], CINEMATIC_FOOT[1]]:
        issues.append("foot must be [32, 92]")
    else:
        metrics["foot"] = foot
    era = data.get("era")
    metrics["era"] = era
    if era not in KNOWN_ERAS:
        issues.append(f"era tag must be one of {', '.join(KNOWN_ERAS)}")
    cell_w, cell_h = CINEMATIC_CELL
    foot_y = CINEMATIC_FOOT[1]
    actions = data.get("actions") if isinstance(data.get("actions"), dict) else {}
    metrics["action_count"] = len(actions)
    if not isinstance(data.get("actions"), dict):
        issues.append("actions must be an object")

    sheet = _open_rgba(folder / "sheet.png", issues, "sheet.png")
    palette = None
    character_palette = folder / "palette.json"
    if not character_palette.is_file():
        character_palette = PALETTES / "character.json"
    if character_palette.is_file():
        try:
            palette = load_palette(character_palette)
            metrics["palette_colors"] = len(palette)
            if len(palette) > 48:
                issues.append(f"palette has {len(palette)} colors, need <= 48")
        except (OSError, ValueError) as error:
            issues.append(f"character palette: {error}")

    muzzle_sheet = sheet
    muzzle_prop = data.get("muzzle_prop")
    if isinstance(muzzle_prop, str) and muzzle_prop:
        variant_path = folder / "variants" / f"{muzzle_prop}.png"
        loaded = _open_rgba(variant_path, issues, f"variants/{muzzle_prop}.png")
        if loaded is not None:
            muzzle_sheet = loaded
            if sheet is not None and loaded.shape != sheet.shape:
                issues.append(f"variants/{muzzle_prop}.png size does not match sheet.png")

    if sheet is not None:
        semi, _opaque = _alpha_metrics(sheet)
        metrics["semi_transparent"] = semi
        if semi:
            issues.append(f"sheet semi-transparent pixels: {semi}")
        if palette is not None:
            off = _off_palette(sheet, palette)
            if off:
                issues.append(f"sheet off-palette pixels: {off}")
        unique = _unique_rgb(sheet)
        metrics["unique_colors"] = unique
        if unique > 48:
            issues.append(f"sheet uses {unique} colors, need <= 48")
        if muzzle_sheet is not None and muzzle_sheet is not sheet:
            semi_v, _ = _alpha_metrics(muzzle_sheet)
            if semi_v:
                issues.append(f"muzzle variant semi-transparent pixels: {semi_v}")
            if palette is not None:
                off_v = _off_palette(muzzle_sheet, palette)
                if off_v:
                    issues.append(f"muzzle variant off-palette pixels: {off_v}")

        drifts = []
        ious = []
        for name, spec in actions.items():
            if not isinstance(spec, dict):
                issues.append(f"{name} must be an object")
                continue
            frames = spec.get("frames")
            if type(frames) is not int or frames < 1:
                issues.append(f"{name} frames must be a positive int")
                continue
            directions = spec.get("directions")
            if not isinstance(directions, dict) or set(directions) != {"front", "side", "back"}:
                issues.append(f"{name} directions must contain front, side, back")
                continue
            for view, variant in directions.items():
                if not isinstance(variant, dict):
                    issues.append(f"{name}.{view} must be an object")
                    continue
                row = variant.get("row")
                if type(row) is not int or row < 0 or (row + 1) * cell_h > sheet.shape[0]:
                    issues.append(f"{name}.{view} row is outside the sheet")
                    continue
                if frames * cell_w > sheet.shape[1]:
                    issues.append(f"{name} frame count is outside the sheet")
                    continue
                hands = _parse_anchor_list(variant.get("hand"), frames, cell_w, cell_h)
                if hands is None:
                    issues.append(f"{name}.{view} hand anchors must be one in-cell point per frame")
                offhands = _parse_anchor_list(variant.get("offhand"), frames, cell_w, cell_h)
                if offhands is None:
                    issues.append(f"{name}.{view} offhand anchors must be one in-cell point per frame")
                muzzles = None
                if view == "side" and "muzzle" in variant:
                    muzzles = _parse_anchor_list(variant.get("muzzle"), frames, cell_w, cell_h)
                    if muzzles is None:
                        issues.append(f"{name}.side muzzle anchors must be one in-cell point per frame")
                if view == "side" and name in CINEMATIC_GUN_ACTIONS and muzzles is None:
                    issues.append(f"{name}.side missing muzzle anchors")
                previous = None
                for frame in range(frames):
                    tile = _cell(sheet, row, frame, (cell_w, cell_h))
                    mask = _silhouette(tile)
                    opaque = int(mask.sum())
                    if opaque < 40:
                        issues.append(f"{name}.{view} frame {frame} is blank or broken")
                        continue
                    bbox = _opaque_bbox(tile)
                    if bbox is not None and name in CINEMATIC_DRIFT_ACTIONS:
                        drift = abs(int(bbox[3]) - foot_y)
                        drifts.append(drift)
                        if drift > 1:
                            issues.append(f"{name}.{view} frame {frame} foot drift {drift}px > 1")
                    if name == "idle" and frame == 0:
                        measured = measure_head_body(tile)
                        if measured is None:
                            issues.append(f"{name}.{view} head-body proportion could not be measured")
                        else:
                            if not 5.6 <= measured["head_body_ratio"] <= 7.4:
                                issues.append(
                                    f"{name}.{view} head-body ratio {measured['head_body_ratio']} outside 5.6-7.4"
                                )
                            if view == "front":
                                metrics["body_height_px"] = measured["body_height_px"]
                                metrics["head_height_px"] = measured["head_height_px"]
                                metrics["head_body_ratio"] = measured["head_body_ratio"]
                                metrics["full_height_px"] = measured["full_height_px"]
                    if hands is not None and not _anchor_on_sprite(mask, hands[frame][0], hands[frame][1]):
                        issues.append(f"{name}.{view} frame {frame} hand anchor is off the sprite")
                    if offhands is not None and not _anchor_on_sprite(mask, offhands[frame][0], offhands[frame][1]):
                        issues.append(f"{name}.{view} frame {frame} offhand anchor is off the sprite")
                    if muzzles is not None and muzzle_sheet is not None:
                        muzzle_tile = _cell(muzzle_sheet, row, frame, (cell_w, cell_h))
                        muzzle_mask = _silhouette(muzzle_tile)
                        if not _anchor_on_sprite(muzzle_mask, muzzles[frame][0], muzzles[frame][1]):
                            issues.append(f"{name}.side frame {frame} muzzle anchor is off the sprite")
                    if previous is not None:
                        union = np.logical_or(previous, mask)
                        inter = np.logical_and(previous, mask)
                        denom = int(union.sum())
                        ious.append(float(inter.sum() / denom) if denom else 1.0)
                    previous = mask
        if metrics["head_body_ratio"] is None:
            issues.append("idle front head-body proportion was not measured")
        metrics["foot_drift_px"] = int(max(drifts) if drifts else 0)
        if ious:
            flicker = float(np.mean([1.0 - value for value in ious]))
            min_iou = float(min(ious))
        else:
            flicker = 0.0
            min_iou = 1.0
        metrics["flicker_score"] = round(flicker, 4)
        metrics["min_iou"] = round(min_iou, 4)
        if flicker > 0.50:
            issues.append(f"silhouette flicker {flicker:.3f} is too high")
        if min_iou < 0.12:
            issues.append(f"silhouette jumped (min IoU {min_iou:.3f})")
        declared_ratio = data.get("head_body_ratio")
        if isinstance(declared_ratio, (int, float)) and metrics["head_body_ratio"] is not None:
            if abs(float(declared_ratio) - float(metrics["head_body_ratio"])) > 0.5:
                issues.append("head_body_ratio does not match the measured sprite")
        declared_body = data.get("body_height_px")
        if isinstance(declared_body, int) and metrics["body_height_px"] is not None:
            if abs(declared_body - int(metrics["body_height_px"])) > 2:
                issues.append("body_height_px does not match the measured sprite")

    listed = data.get("variants") if isinstance(data.get("variants"), list) else []
    for prop_id in listed:
        path = folder / "variants" / f"{prop_id}.png"
        if not path.is_file():
            issues.append(f"missing variant {prop_id}")
            continue
        variant = _open_rgba(path, issues, f"variants/{prop_id}.png")
        if variant is None:
            continue
        semi_v, _ = _alpha_metrics(variant)
        if semi_v:
            issues.append(f"variants/{prop_id}.png semi-transparent pixels: {semi_v}")
        if palette is not None:
            off_v = _off_palette(variant, palette)
            if off_v:
                issues.append(f"variants/{prop_id}.png off-palette pixels: {off_v}")
        if _unique_rgb(variant) > 48:
            issues.append(f"variants/{prop_id}.png uses more than 48 colors")

    _require_source(folder, issues)
    return _result(issues, metrics)


def quarantine_failed_asset(asset_dir: Path, report: dict, quarantine_root: Path) -> Path:
    """Copy a failed candidate aside and write a failure manifest.

    The source folder is left untouched, and an existing quarantine folder is never
    overwritten, so a good library pack cannot be clobbered by a later failure.
    """
    source = Path(asset_dir)
    root = Path(quarantine_root)
    root.mkdir(parents=True, exist_ok=True)
    if source.exists():
        source_res = source.resolve()
        root_res = root.resolve()
        if root_res == source_res or source_res in root_res.parents or root_res in source_res.parents:
            raise ValueError("quarantine_root must not be inside the asset directory or contain it")
    name = source.name or "asset"
    dest = root / name
    suffix = 2
    while dest.exists():
        dest = root / f"{name}__{suffix}"
        suffix += 1
    if source.is_dir():
        shutil.copytree(source, dest)
    else:
        dest.mkdir(parents=True, exist_ok=True)
    payload = report if isinstance(report, dict) else {"raw": str(report)}
    manifest = {
        "asset": str(source),
        "quarantined_to": str(dest),
        "ok": bool(payload.get("ok")) if isinstance(payload, dict) else False,
        "issues": list(payload.get("issues") or []) if isinstance(payload, dict) else [],
        "metrics": payload.get("metrics") if isinstance(payload, dict) and isinstance(payload.get("metrics"), dict) else {},
        "report": payload,
    }
    (dest / "failure_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return dest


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
