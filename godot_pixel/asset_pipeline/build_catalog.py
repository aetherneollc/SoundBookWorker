#!/usr/bin/env python3
"""Scan godot_pixel/library into catalog.json for CF model selection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CANVAS = {"master": [320, 320], "landscape": [320, 180], "portrait": [180, 320]}
ACTIONS = {
    "required": ["idle", "walk", "reach", "use", "react", "sit"],
    "optional": ["talk", "phone", "drink", "wave", "sad", "run", "ride"],
}
EFFECTS = ["snow", "rain", "petals", "steam", "flicker", "neon_blink", "window_glow"]
CARDS = ["phone", "sms", "notice", "title"]
DEFAULT_LANES = {"far": 204, "mid": 222, "near": 240}


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _scene_entry(data: dict) -> dict | None:
    scene_id = data.get("scene_id")
    if not scene_id:
        return None
    states_out = {}
    raw_states = data.get("states") or {}
    if isinstance(raw_states, dict):
        for key, spec in raw_states.items():
            if isinstance(spec, dict) and isinstance(spec.get("values"), dict):
                states_out[key] = list(spec["values"].keys())
            elif isinstance(spec, list):
                states_out[key] = list(spec)
    lanes = data.get("lanes") if isinstance(data.get("lanes"), dict) else dict(DEFAULT_LANES)
    return {
        "scene_id": scene_id,
        "title": data.get("title") or "",
        "template": data.get("template") or "",
        "time_of_day": data.get("time_of_day") or "",
        "tags": list(data.get("tags") or []),
        "lanes": {
            "far": lanes.get("far", DEFAULT_LANES["far"]),
            "mid": lanes.get("mid", DEFAULT_LANES["mid"]),
            "near": lanes.get("near", DEFAULT_LANES["near"]),
        },
        "walk_x": list(data.get("walk_x") or [16, 304]),
        "anchors": data.get("anchors") if isinstance(data.get("anchors"), dict) else {},
        "states": states_out,
    }


def _character_entry(data: dict) -> dict | None:
    char_id = data.get("char_id")
    if not char_id:
        return None
    actions = data.get("actions") if isinstance(data.get("actions"), dict) else {}
    return {
        "char_id": char_id,
        "name": data.get("name") or "",
        "tags": list(data.get("tags") or []),
        "actions": list(actions.keys()),
    }


def _prop_entry(data: dict) -> dict | None:
    prop_id = data.get("prop_id")
    if not prop_id:
        return None
    states = data.get("states") if isinstance(data.get("states"), dict) else {}
    return {
        "prop_id": prop_id,
        "title": data.get("title") or "",
        "tags": list(data.get("tags") or []),
        "states": list(states.keys()),
        "holdable": bool(data.get("holdable", False)),
    }


def _scan(folder: Path, filename: str, build) -> list:
    if not folder.is_dir():
        return []
    items = []
    for child in sorted(folder.iterdir(), key=lambda path: path.name):
        if not child.is_dir():
            continue
        data = _load(child / filename)
        if not data:
            continue
        entry = build(data)
        if entry:
            items.append(entry)
    return items


def build_catalog(library_dir) -> dict:
    root = Path(library_dir)
    scenes = _scan(root / "scenes", "scene.json", _scene_entry)
    characters = _scan(root / "characters", "character.json", _character_entry)
    props = _scan(root / "props", "prop.json", _prop_entry)
    scenes.sort(key=lambda item: item["scene_id"])
    characters.sort(key=lambda item: item["char_id"])
    props.sort(key=lambda item: item["prop_id"])
    return {
        "schema_version": 1,
        "canvas": dict(CANVAS),
        "scenes": scenes,
        "characters": characters,
        "props": props,
        "actions": {"required": list(ACTIONS["required"]), "optional": list(ACTIONS["optional"])},
        "effects": list(EFFECTS),
        "cards": list(CARDS),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", default="godot_pixel/library")
    parser.add_argument("--out", default=None, help="write JSON here; omit to print only")
    arguments = parser.parse_args(argv)
    catalog = build_catalog(arguments.library)
    text = json.dumps(catalog, ensure_ascii=False, indent=2)
    if arguments.out:
        out = Path(arguments.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
