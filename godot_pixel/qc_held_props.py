"""Post-render QC for held props.

A prop may be visible only when a measured pose puts it in the hand, when the
body sheet already contains it, or when it is a natural weapon drawn as part of
the body. Anything else is a floating prop and fails.

``character.json`` grip anchors (one entry per animation frame; ``null`` means
that frame has no measured hand, so the prop must not be drawn)::

    "grip_anchors": {
      "<variant>": {
        "<action>": {
          "<dir>": [ [gx, gy] | null, ... ]
        }
      }
    }

Example: ``grip_anchors["grip_chest"]["idle"]["side"][frame_index]``.

``held_props.jsonl`` is one JSON object per held item per frame::

    {
      "frame": 24,
      "actor_id": "lin",
      "instance_id": "phone",
      "prop_id": "phone_handset",
      "action": "use",
      "dir": "side",
      "anim_index": 0,
      "mode": "posed_grip",
      "grip_source": "measured",
      "natural": false,
      "kind": "",
      "variant": "grip_chest",
      "warning": "",
      "grip_world": [x, y],
      "prop_bbox": [x, y, w, h],
      "hand_bbox": [x, y, w, h],
      "overlap_px": 12
    }

``mode`` is ``baked_variant``, ``natural_weapon``, ``posed_grip``, or
``unposed_pocketed``. ``grip_source`` for a drawn pose is ``measured``.
``overlay_legacy`` and sources ``default``, ``heuristic``, and ``guessed``
are rejected.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEAPONS_PATH = ROOT / "weapons.json"

BAD_GRIP_SOURCES = {"default", "heuristic", "guessed"}
# A separate sprite was pasted on top of the body.
OVERLAY_MODES = {"posed_grip", "overlay_legacy"}
# These modes do not paste a second sprite.
SAFE_DRAW_MODES = {"baked_variant", "natural_weapon", "unposed_pocketed"}


def _load_weapons() -> dict:
    if not WEAPONS_PATH.is_file():
        return {}
    data = json.loads(WEAPONS_PATH.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def weapon_kind(prop_id: str, weapons: dict | None = None) -> dict | None:
    """First ``weapons.json`` match for ``prop_id``, or None when nothing matches.

    Unknown ids are not forced onto the fallback kind. A phone is not a sword.
    """
    catalog = _load_weapons() if weapons is None else weapons
    if not prop_id:
        return None
    for entry in catalog.get("match") or []:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        pattern, name = str(entry[0]), str(entry[1])
        if re.search(pattern, prop_id):
            raw = (catalog.get("kinds") or {}).get(name) or {}
            spec = dict(raw) if isinstance(raw, dict) else {}
            spec["kind"] = name
            return spec
    return None


def _catalog_natural(prop_id: str, weapons: dict) -> bool:
    spec = weapon_kind(prop_id, weapons)
    return bool(spec and spec.get("natural"))


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _is_natural_overlay(record: dict, weapons: dict) -> bool:
    mode = str(record.get("mode") or "")
    if mode in SAFE_DRAW_MODES:
        return False
    prop_id = str(record.get("prop_id") or "")
    marked = bool(record.get("natural")) or _catalog_natural(prop_id, weapons)
    if not marked:
        return False
    return mode in OVERLAY_MODES or mode not in SAFE_DRAW_MODES


def _is_floating(record: dict, weapons: dict) -> bool:
    mode = str(record.get("mode") or "")
    source = str(record.get("grip_source") or "")
    if mode == "overlay_legacy" or source in BAD_GRIP_SOURCES:
        return True
    if mode == "posed_grip" and (source != "measured" or _as_int(record.get("overlap_px", 0)) <= 0):
        return True
    return _is_natural_overlay(record, weapons)


def check_held_props(jsonl_path: Path | str, *, fail_on_unposed: bool = False) -> dict:
    """Read ``held_props.jsonl`` and reject any pose that can float."""
    path = Path(jsonl_path)
    errors: list[dict] = []
    warnings: list[dict] = []
    total = 0
    visible_posed = 0
    baked = 0
    natural = 0
    unposed = 0
    weapons = _load_weapons()
    if not path.is_file():
        return {
            "ok": False,
            "total_records": 0,
            "visible_posed": 0,
            "baked": 0,
            "natural": 0,
            "unposed_pocketed": 0,
            "errors": [{"line": 0, "reason": "missing_file", "path": str(path)}],
            "warnings": [],
        }
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        total += 1
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append({"line": line_no, "reason": "bad_json", "detail": str(exc)})
            continue
        if not isinstance(record, dict):
            errors.append({"line": line_no, "reason": "bad_json", "detail": "record is not an object"})
            continue
        mode = str(record.get("mode") or "")
        source = str(record.get("grip_source") or "")
        prop_id = str(record.get("prop_id") or "")
        frame = record.get("frame")
        base = {"line": line_no, "frame": frame, "prop_id": prop_id, "mode": mode, "grip_source": source}
        if mode == "posed_grip":
            visible_posed += 1
        elif mode == "baked_variant":
            baked += 1
        elif mode == "natural_weapon":
            natural += 1
        elif mode == "unposed_pocketed":
            unposed += 1
            warnings.append({**base, "reason": "unposed_pocketed", "warning": record.get("warning") or "prop_unposed"})
            if fail_on_unposed:
                errors.append({**base, "reason": "unposed_pocketed"})
        if mode == "posed_grip" and source != "measured":
            errors.append({**base, "reason": "grip_source", "detail": "posed_grip requires grip_source measured"})
        if mode == "posed_grip" and _as_int(record.get("overlap_px", 0)) <= 0:
            errors.append({**base, "reason": "overlap", "detail": "posed prop does not overlap the hand"})
        if mode == "overlay_legacy" or source in BAD_GRIP_SOURCES:
            errors.append({**base, "reason": "legacy_overlay", "detail": "guessed or legacy held-prop placement"})
        if _is_natural_overlay(record, weapons):
            errors.append({**base, "reason": "natural_weapon_overlay", "detail": "natural weapon was drawn as its own sprite"})
    return {
        "ok": not errors,
        "total_records": total,
        "visible_posed": visible_posed,
        "baked": baked,
        "natural": natural,
        "unposed_pocketed": unposed,
        "errors": errors,
        "warnings": warnings,
    }


def check_regression_frames(
    frames_dir: Path | str,
    timestamps_s: list[float] | None = None,
    fps: int = 24,
) -> dict:
    """Inspect held-prop logs (and frame PNGs, when present) at fixed timestamps.

    Default timestamps 1s, 6s, 10s, and 19s are frames 24, 144, 240, and 456 at
    24 fps. A frame is clean when nothing at that index was pasted without a
    measured overlap, and every posed prop overlaps its hand box.
    """
    if timestamps_s is None:
        timestamps_s = [1.0, 6.0, 10.0, 19.0]
    frames = [int(round(float(stamp) * int(fps))) for stamp in timestamps_s]
    root = Path(frames_dir)
    jsonl: Path | None = None
    png_dir: Path | None = None
    if root.suffix.lower() == ".jsonl":
        jsonl = root
        png_dir = root.parent
    else:
        png_dir = root
        direct = root / "held_props.jsonl"
        parent = root.parent / "held_props.jsonl"
        if direct.is_file():
            jsonl = direct
        elif parent.is_file():
            jsonl = parent
    weapons = _load_weapons()
    floating: list[dict] = []
    errors: list[dict] = []
    wanted = set(frames)
    if jsonl is None or not jsonl.is_file():
        errors.append({"reason": "missing_log", "path": str(root)})
    else:
        for line_no, raw in enumerate(jsonl.read_text(encoding="utf-8").splitlines(), 1):
            line = raw.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            if _as_int(record.get("frame", -1), -1) not in wanted:
                continue
            if _is_floating(record, weapons):
                floating.append({
                    "line": line_no,
                    "frame": record.get("frame"),
                    "prop_id": record.get("prop_id"),
                    "mode": record.get("mode"),
                    "grip_source": record.get("grip_source"),
                    "overlap_px": record.get("overlap_px"),
                })
    pngs: list[str] = []
    if png_dir is not None and png_dir.is_dir():
        for index in frames:
            for name in (f"frame{index:08d}.png", f"frame{index}.png", f"{index:08d}.png"):
                candidate = png_dir / name
                if candidate.is_file() and candidate.stat().st_size > 0:
                    pngs.append(str(candidate))
                    break
    connected = not floating
    return {
        "ok": not floating and not errors,
        "frames": frames,
        "timestamps_s": [float(stamp) for stamp in timestamps_s],
        "fps": int(fps),
        "floating": floating,
        "connected": connected,
        "pngs_found": pngs,
        "jsonl": str(jsonl) if jsonl else "",
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="QC a held_props.jsonl log for floating props")
    parser.add_argument("jsonl", type=Path, help="path to held_props.jsonl")
    parser.add_argument(
        "--strict-unposed",
        action="store_true",
        help="also fail when a held prop was pocketed because no pose measured it",
    )
    args = parser.parse_args(argv)
    report = check_held_props(args.jsonl, fail_on_unposed=args.strict_unposed)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
