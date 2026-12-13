#!/usr/bin/env python3
"""Validate a character pack against the Character Material Contract v2.

    python character_contract.py library/characters/some_id
    python character_contract.py library/characters --strict

``validate`` reads ``character.json``, ``sheet.png``, and ``variants/*.png``.
A v2 pack is ``contract_ok`` only when the cell is 96×96 or 128×96, idle and
walk bodies are 75±3px, hand anchors are measured rather than one hardcoded
point, both grip variants carry a measured fist, and no weapon frame has a
detached fragment. A v1 pack is reported as ``legacy_v1`` and is not grip-ready.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from sprite_finish import (  # noqa: E402
    BODY_H_TOLERANCE,
    GRIP_VARIANTS,
    SCHEMA_VERSION,
    STD_CELL,
    STD_FOOT,
    TARGET_BODY_H,
    WIDE_CELL,
    WIDE_FOOT,
    check_body_connectivity,
)

_CELL_STANDARDS = {
    (int(STD_CELL[0]), int(STD_CELL[1])): (int(STD_FOOT[0]), int(STD_FOOT[1])),
    (int(WIDE_CELL[0]), int(WIDE_CELL[1])): (int(WIDE_FOOT[0]), int(WIDE_FOOT[1])),
}
_ABSENT = object()
_DETACHED_PX = 4
_FIST_RADIUS = 3

__all__ = ["validate", "audit_library", "main"]


def validate(folder: Path | str) -> dict:
    """Return a structured contract report for one character folder."""
    folder = Path(folder)
    report = _blank(folder.name)
    character_path = folder / "character.json"
    if not character_path.is_file():
        report["errors"].append("character.json is missing")
        return _close(report, None)
    try:
        document = json.loads(character_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        report["errors"].append(f"character.json is not valid JSON ({exc.msg})")
        return _close(report, None)
    if not isinstance(document, dict):
        report["errors"].append("character.json must be an object")
        return _close(report, None)

    if isinstance(document.get("char_id"), str) and document["char_id"].strip():
        report["char_id"] = document["char_id"].strip()
    else:
        report["errors"].append("character.json is missing char_id")
    version = _schema_version(document.get("schema_version"))
    report["schema_version"] = version
    report["provider"] = _provider(folder, document)
    if "natural_weapons" in document:
        report["natural_weapons"] = document.get("natural_weapons")
    if version is None:
        report["errors"].append("schema_version must be 1 or 2")
    elif version not in (1, 2):
        report["errors"].append(f"unsupported schema_version {version}; expected {SCHEMA_VERSION}")

    cell = _pair(document.get("cell"))
    foot = _pair(document.get("foot"))
    if cell is None:
        report["errors"].append("cell must be [width, height]")
    if foot is None:
        report["errors"].append("foot must be [x, y]")
    actions = document.get("actions")
    if not isinstance(actions, dict) or not actions:
        report["errors"].append("actions must be a non-empty object")
        actions = {}

    _check_cell(report, version, cell, foot)
    _check_hands(report, version, actions, foot)
    sheet = _load_sheet(folder / "sheet.png", report, "sheet.png")
    if sheet is not None and cell is not None:
        _check_body_height(report, version, sheet, cell, actions)
    _check_grips(report, version, document, actions, cell, folder)
    if cell is not None:
        _check_connectivity(report, version, document, actions, cell, folder, sheet)
    elif document.get("natural_weapons") or document.get("variants"):
        report["warnings"].append("skipped connectivity checks because cell is missing")

    report["stats"]["cell"] = list(cell) if cell is not None else None
    report["stats"]["foot"] = list(foot) if foot is not None else None
    return _close(report, version)


def audit_library(library_chars_dir: Path | str) -> list[dict]:
    """Validate one character folder, or every character under a library root."""
    root = Path(library_chars_dir)
    if (root / "character.json").is_file():
        return [validate(root)]
    if not root.exists():
        return [_blank_error(root.name, f"{root} does not exist")]
    if not root.is_dir():
        return [_blank_error(root.name, f"{root} is not a character folder or library root")]
    folders = sorted(
        child for child in root.iterdir()
        if child.is_dir() and not child.name.startswith(".") and (child / "character.json").is_file()
    )
    if not folders:
        return [_blank_error(root.name, f"no character.json under {root}")]
    return [validate(folder) for folder in folders]


def main(argv: list[str] | None = None) -> int:
    """Print a JSON summary. Exit 1 when a pack has errors, or when ``--strict`` and it is not v2-clean."""
    parser = argparse.ArgumentParser(description="Validate Character Material Contract v2 character packs")
    parser.add_argument("path", help="a character folder or a library/characters root")
    parser.add_argument("--strict", action="store_true", help="fail unless every pack is contract_ok")
    args = parser.parse_args(argv)
    root = Path(args.path)
    results = audit_library(root)
    summary = {
        "path": str(root),
        "count": len(results),
        "ok_count": sum(1 for item in results if item["ok"]),
        "contract_ok_count": sum(1 for item in results if item["contract_ok"]),
        "ok": bool(results) and all(item["ok"] for item in results),
        "contract_ok": bool(results) and all(item["contract_ok"] for item in results),
        "results": results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.strict:
        return 0 if summary["contract_ok"] else 1
    return 0 if summary["ok"] else 1


# ---------------------------------------------------------------- checks


def _check_cell(report: dict, version: int | None, cell, foot) -> None:
    if cell is None or foot is None:
        return
    standard = _CELL_STANDARDS.get(cell) == foot
    if version is not None and version >= 2 and not standard:
        report["errors"].append(
            f"cell {list(cell)} foot {list(foot)} is not a v2 standard "
            f"({STD_CELL[0]}x{STD_CELL[1]} foot {list(STD_FOOT)} or "
            f"{WIDE_CELL[0]}x{WIDE_CELL[1]} foot {list(WIDE_FOOT)})"
        )
    elif version == 1 and not standard:
        report["warnings"].append(
            f"legacy cell {list(cell)} foot {list(foot)} is outside the v2 cell standard"
        )


def _check_hands(report: dict, version: int | None, actions: dict, foot) -> None:
    points = _hand_points(actions)
    report["stats"]["hand_unique"] = len(set(points))
    if len(points) < 2 or len(set(points)) != 1:
        return
    only = points[0]
    classic = (foot[0] + 9, foot[1] - 38) if foot is not None else None
    if only == classic:
        message = (
            f"hardcoded hand [{only[0]}, {only[1]}] is constant across every action and frame "
            "(foot+[9, -38])"
        )
    else:
        message = f"hardcoded hand [{only[0]}, {only[1]}] is constant across every action and frame"
    if version is not None and version >= 2:
        report["errors"].append(message)
    else:
        report["warnings"].append(message)


def _check_body_height(report: dict, version: int | None, sheet: np.ndarray, cell, actions: dict) -> None:
    low = TARGET_BODY_H - BODY_H_TOLERANCE
    high = TARGET_BODY_H + BODY_H_TOLERANCE
    heights: dict[str, list[int]] = {}
    saw_action = False
    for action, _row, col, frame in _unique_frames(sheet, cell, actions, sampled_only=True):
        saw_action = True
        if frame is None:
            report["errors"].append(f"{action} frame {col} is outside sheet.png")
            continue
        height = _body_height(frame)
        if height is None:
            report["warnings"].append(f"{action} frame {col} is empty")
            continue
        heights.setdefault(action, []).append(height)
        if low <= height <= high:
            continue
        message = f"{action} frame {col} body height {height}px outside {TARGET_BODY_H}±{BODY_H_TOLERANCE}"
        if version is not None and version >= 2:
            report["errors"].append(message)
        else:
            report["warnings"].append(message)
    report["stats"]["body_heights"] = heights
    flat = [value for values in heights.values() for value in values]
    report["stats"]["min_body_h"] = min(flat) if flat else None
    report["stats"]["max_body_h"] = max(flat) if flat else None
    if version is not None and version >= 2 and saw_action and not flat:
        report["errors"].append("no measurable idle or walk body height")
    elif version is not None and version >= 2 and not saw_action:
        report["errors"].append("no idle or walk frames to measure body height")


def _check_grips(report: dict, version: int | None, document: dict, actions: dict, cell, folder: Path) -> None:
    present, missing = _grip_presence(document, folder)
    report["present_grip_variants"] = present
    report["missing_grip_variants"] = missing
    if version == 1:
        report["warnings"].append(
            "legacy schema_version 1; Character Material Contract v2 grip support requires schema_version 2"
        )
        return
    if version is None or version < 2:
        return
    for name in missing:
        report["errors"].append(f"{name} is missing (no variants/{name}.png)")
    _warn_unlisted_grips(report, document)
    if cell is None:
        return
    for name in present:
        image = _load_sheet(folder / "variants" / f"{name}.png", report, f"variants/{name}.png")
        if image is None:
            continue
        covered = _covered_actions(document, name, actions)
        if not covered:
            report["errors"].append(f"{name} does not cover any actions")
            continue
        for action in covered:
            entry = actions.get(action) or {}
            directions = entry.get("directions") if isinstance(entry, dict) else None
            if not isinstance(directions, dict) or not directions:
                report["errors"].append(f"{name} {action} has no directions")
                continue
            count = _frame_count(entry)
            for direction, view in directions.items():
                row = int(view.get("row") or 0) if isinstance(view, dict) else 0
                for col in range(count):
                    point = _lookup_grip(document, name, action, str(direction), col)
                    where = f"{name} {action}/{direction} frame {col}"
                    if point is _ABSENT or point is None:
                        report["errors"].append(f"{where} grip is missing")
                        continue
                    if not _inside(point, cell):
                        report["errors"].append(f"{where} grip {point} is outside the cell")
                        continue
                    frame = _cell_frame(image, cell, row, col)
                    if frame is None:
                        report["errors"].append(f"{where} is outside the variant sheet")
                        continue
                    if not _opaque_near(frame, point[0], point[1], _FIST_RADIUS):
                        report["errors"].append(f"{where} has no opaque fist within 3px of {point}")


def _check_connectivity(
    report: dict,
    version: int | None,
    document: dict,
    actions: dict,
    cell,
    folder: Path,
    sheet: np.ndarray | None,
) -> None:
    checked = 0
    detached = 0
    if _natural_weapons_set(document) and sheet is not None:
        found, frames = _scan_sheet(sheet, cell, actions)
        checked += frames
        detached += len(found)
        report["errors"].extend(_detached_messages("sheet", found))
    for name in _weapon_names(document):
        path = folder / "variants" / f"{name}.png"
        if not path.is_file():
            message = f"{name} weapon sheet is missing"
            if version is not None and version >= 2:
                report["errors"].append(message)
            else:
                report["warnings"].append(message)
            continue
        image = _load_sheet(path, report, f"variants/{name}.png")
        if image is None:
            continue
        found, frames = _scan_sheet(image, cell, actions)
        checked += frames
        detached += len(found)
        report["errors"].extend(_detached_messages(name, found))
    report["stats"]["frames_checked"] = int(report["stats"].get("frames_checked", 0) + checked)
    report["stats"]["detached_frames"] = int(detached)


def _scan_sheet(sheet: np.ndarray, cell, actions: dict):
    found = []
    frames = 0
    for action, _row, col, frame in _unique_frames(sheet, cell, actions, sampled_only=False):
        if frame is None:
            continue
        frames += 1
        connectivity = check_body_connectivity(frame, min_fragment_px=_DETACHED_PX)
        if connectivity["connected"]:
            continue
        areas = [int(item["area"]) for item in connectivity["detached_components"]]
        found.append((action, col, areas))
    return found, frames


def _detached_messages(label: str, found: list) -> list[str]:
    return [
        f"{label} {action} frame {col} has detached fragment(s) area {areas}"
        for action, col, areas in found
    ]


# ---------------------------------------------------------------- sheets and grips


def _grip_presence(document: dict, folder: Path) -> tuple[list[str], list[str]]:
    present = []
    missing = []
    for name in GRIP_VARIANTS:
        if (folder / "variants" / f"{name}.png").is_file():
            present.append(name)
        else:
            missing.append(name)
    return present, missing


def _listed_names(document: dict) -> set[str]:
    names: set[str] = set()
    for key in ("variants", "grip_variants"):
        value = document.get(key)
        if isinstance(value, dict):
            names.update(str(item) for item in value)
        elif isinstance(value, (list, tuple)):
            names.update(str(item) for item in value)
    return names


def _covered_actions(document: dict, variant: str, actions: dict) -> list[str]:
    variant_actions = document.get("variant_actions")
    if isinstance(variant_actions, dict) and isinstance(variant_actions.get(variant), (list, tuple)):
        listed = [name for name in variant_actions[variant] if name in actions]
        if listed:
            return listed
    grip_variants = document.get("grip_variants")
    if isinstance(grip_variants, dict) and isinstance(grip_variants.get(variant), (list, tuple)):
        listed = [name for name in grip_variants[variant] if name in actions]
        if listed:
            return listed
    return list(actions)


def _lookup_grip(document: dict, variant: str, action: str, direction: str, frame_index: int):
    """A measured ``[gx, gy]``, ``None`` when the slot is null, or ``_ABSENT`` when unwritten."""
    anchors = document.get("grip_anchors")
    if isinstance(anchors, dict) and variant in anchors:
        point = _from_action_node(anchors[variant], action, direction, frame_index)
        if point is not _ABSENT:
            return point
    entry = (document.get("actions") or {}).get(action) or {}
    grip = entry.get("grip") if isinstance(entry, dict) else None
    if isinstance(grip, dict) and variant in grip:
        point = _from_action_node({action: grip[variant]}, action, direction, frame_index)
        if point is not _ABSENT:
            return point
    directions = entry.get("directions") if isinstance(entry, dict) else None
    view = directions.get(direction) if isinstance(directions, dict) else None
    view_grip = view.get("grip") if isinstance(view, dict) else None
    if isinstance(view_grip, dict) and variant in view_grip:
        return _coerce_frame(view_grip[variant], frame_index)
    if isinstance(anchors, dict) and variant in anchors:
        return None
    if isinstance(grip, dict) and variant in grip:
        return None
    return _ABSENT


def _from_action_node(node, action: str, direction: str, frame_index: int):
    if isinstance(node, dict) and action in node:
        return _from_direction_node(node[action], direction, frame_index)
    if not isinstance(node, dict):
        return _coerce_frame(node, frame_index)
    return _ABSENT


def _from_direction_node(node, direction: str, frame_index: int):
    if node is None:
        return None
    if isinstance(node, dict):
        if direction in node:
            return _coerce_frame(node[direction], frame_index)
        return _ABSENT
    return _coerce_frame(node, frame_index)


def _coerce_frame(value, frame_index: int):
    if value is None:
        return None
    if _is_point(value):
        if value[0] is None or value[1] is None:
            return None
        return [int(round(float(value[0]))), int(round(float(value[1])))]
    if isinstance(value, list):
        if frame_index >= len(value):
            return None
        item = value[frame_index]
        if item is None:
            return None
        if _is_point(item):
            if item[0] is None or item[1] is None:
                return None
            return [int(round(float(item[0]))), int(round(float(item[1])))]
        return None
    return _ABSENT


def _weapon_names(document: dict) -> list[str]:
    names: list[str] = []
    seen = set(GRIP_VARIANTS)

    def add(value) -> None:
        if isinstance(value, str):
            items = [value]
        elif isinstance(value, (list, tuple)):
            items = list(value)
        else:
            return
        for item in items:
            text = str(item)
            if not text or text in seen:
                continue
            seen.add(text)
            names.append(text)

    for key in ("natural_weapons", "weapons", "weapon_variants"):
        add(document.get(key))
    if isinstance(document.get("weapon"), str):
        add(document["weapon"])
    add(document.get("variants"))
    return names


def _natural_weapons_set(document: dict) -> bool:
    value = document.get("natural_weapons")
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return len(value) > 0
    return bool(value)


def _hand_points(actions: dict) -> list[tuple[int, int]]:
    points: list[tuple[int, int]] = []
    for entry in actions.values():
        if not isinstance(entry, dict):
            continue
        directions = entry.get("directions")
        if not isinstance(directions, dict):
            continue
        for view in directions.values():
            if isinstance(view, dict):
                points.extend(_points_of(view.get("hand")))
    return points


def _points_of(value) -> list[tuple[int, int]]:
    if _is_point(value):
        if value[0] is None or value[1] is None:
            return []
        return [(int(round(float(value[0]))), int(round(float(value[1]))))]
    if not isinstance(value, list):
        return []
    points = []
    for item in value:
        if _is_point(item) and item[0] is not None and item[1] is not None:
            points.append((int(round(float(item[0]))), int(round(float(item[1])))))
    return points


def _unique_frames(sheet: np.ndarray, cell, actions: dict, *, sampled_only: bool):
    seen: set[tuple[int, int]] = set()
    for name, entry in actions.items():
        if sampled_only and not _sampled_action(name):
            continue
        if not isinstance(entry, dict):
            continue
        directions = entry.get("directions") if isinstance(entry.get("directions"), dict) else {}
        rows = []
        for view in directions.values():
            if isinstance(view, dict):
                rows.append(int(view.get("row") or 0))
        if not rows:
            rows = [0]
        for row in dict.fromkeys(rows):
            for col in range(_frame_count(entry)):
                key = (int(row), int(col))
                if key in seen:
                    continue
                seen.add(key)
                yield name, int(row), int(col), _cell_frame(sheet, cell, int(row), int(col))


def _sampled_action(name: str) -> bool:
    key = str(name).lower()
    return key == "idle" or key == "walk" or key.startswith("idle_") or key.startswith("walk_")


def _frame_count(entry: dict) -> int:
    try:
        return max(0, int(entry.get("frames") or 0))
    except (TypeError, ValueError):
        return 0


def _cell_frame(sheet: np.ndarray, cell, row: int, col: int) -> np.ndarray | None:
    width, height = int(cell[0]), int(cell[1])
    y0, x0 = row * height, col * width
    y1, x1 = y0 + height, x0 + width
    if y0 < 0 or x0 < 0 or y1 > sheet.shape[0] or x1 > sheet.shape[1]:
        return None
    return sheet[y0:y1, x0:x1]


def _body_height(frame: np.ndarray) -> int | None:
    rows = np.nonzero(frame[..., 3] == 255)[0]
    if len(rows) == 0:
        return None
    return int(rows.max() - rows.min() + 1)


def _opaque_near(frame: np.ndarray, x: int, y: int, radius: int) -> bool:
    height, width = frame.shape[:2]
    if not (0 <= x < width and 0 <= y < height):
        return False
    y0, y1 = max(0, y - radius), min(height, y + radius + 1)
    x0, x1 = max(0, x - radius), min(width, x + radius + 1)
    ys, xs = np.nonzero(frame[y0:y1, x0:x1, 3] == 255)
    if len(xs) == 0:
        return False
    return bool(np.any((xs + x0 - x) ** 2 + (ys + y0 - y) ** 2 <= radius * radius))


def _inside(point: list[int], cell) -> bool:
    return 0 <= int(point[0]) < int(cell[0]) and 0 <= int(point[1]) < int(cell[1])


def _load_sheet(path: Path, report: dict, label: str) -> np.ndarray | None:
    if not path.is_file():
        if label == "sheet.png":
            report["errors"].append("sheet.png is missing")
        return None
    try:
        with Image.open(path) as image:
            return np.array(image.convert("RGBA"), copy=True)
    except OSError as exc:
        report["errors"].append(f"{label} could not be read ({exc})")
        return None


# ---------------------------------------------------------------- report shape


def _blank(char_id: str) -> dict:
    return {
        "char_id": char_id,
        "ok": False,
        "contract_ok": False,
        "schema_version": None,
        "provider": None,
        "legacy_v1": False,
        "errors": [],
        "warnings": [],
        "missing_grip_variants": [],
        "present_grip_variants": [],
        "natural_weapons": None,
        "stats": {},
    }


def _blank_error(char_id: str, message: str) -> dict:
    report = _blank(char_id)
    report["errors"].append(message)
    return _close(report, None)


def _close(report: dict, version: int | None) -> dict:
    report["legacy_v1"] = version == 1
    report["schema_version"] = version
    report["ok"] = not report["errors"]
    report["contract_ok"] = bool(report["ok"] and version == SCHEMA_VERSION)
    return report


def _schema_version(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if float(value) != int(value):
        return None
    number = int(value)
    if number < 1:
        return None
    return number


def _pair(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        return int(value[0]), int(value[1])
    except (TypeError, ValueError):
        return None


def _is_point(value) -> bool:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return False
    return all(
        part is None or (isinstance(part, (int, float)) and not isinstance(part, bool))
        for part in value
    )


def _provider(folder: Path, document: dict) -> str | None:
    own = document.get("provider")
    if isinstance(own, str) and own.strip():
        return own.strip()
    source_path = folder / "source.json"
    if not source_path.is_file():
        return None
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("provider"), str) and payload["provider"].strip():
        return payload["provider"].strip()
    return None


# The listed-but-not-on-disk case is already "missing". Warn when the png exists
# without a variants entry so a pack can still be discovered by hand.
def _warn_unlisted_grips(report: dict, document: dict) -> None:
    listed = _listed_names(document)
    for name in report["present_grip_variants"]:
        if name not in listed:
            report["warnings"].append(f"{name}.png is not listed in variants or grip_variants")


if __name__ == "__main__":
    raise SystemExit(main())
