#!/usr/bin/env python3
"""Scan godot_pixel/library into catalog.json for CF model selection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from asset_era_gate import infer_asset_tags  # noqa: E402

CANVAS = {"master": [320, 320], "landscape": [320, 180], "portrait": [180, 320]}
ACTIONS = {
    "required": ["idle", "walk", "reach", "use", "react", "sit"],
    "optional": ["talk", "phone", "drink", "wave", "sad", "run", "ride"],
}
# Present on newer combat sheets only. Old characters keep working without them.
COMBAT_OPTIONAL = ["aim", "aim_rifle", "shoot", "shoot_rifle", "slash", "hit", "die"]
VEHICLE_SKIP_UNLESS_JSON = {"traffic", "iso_units", "chase"}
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
    entry = {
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
    return _with_era(entry, "scene", str(scene_id), data)


def _with_era(entry: dict | None, kind: str, asset_id: str, meta: dict) -> dict | None:
    if entry is None:
        return None
    entry.update(infer_asset_tags(kind, asset_id, meta))
    return entry


def _character_entry(data: dict) -> dict | None:
    char_id = data.get("char_id")
    if not char_id:
        return None
    actions = data.get("actions") if isinstance(data.get("actions"), dict) else {}
    entry = {
        "char_id": char_id,
        "name": data.get("name") or "",
        "tags": list(data.get("tags") or []),
        "actions": list(actions.keys()),
    }
    return _with_era(entry, "character", str(char_id), data)


def _vehicle_entry(data: dict) -> dict | None:
    vehicle_id = data.get("vehicle_id")
    if not vehicle_id:
        return None
    entry = {"vehicle_id": vehicle_id, "mode": data.get("mode") or ""}
    title = data.get("title")
    if isinstance(title, str) and title.strip():
        entry["title"] = title
    tags = data.get("tags")
    if isinstance(tags, list) and tags:
        entry["tags"] = list(tags)
    return _with_era(entry, "vehicle", str(vehicle_id), data)


def _prop_entry(data: dict) -> dict | None:
    prop_id = data.get("prop_id")
    if not prop_id:
        return None
    states = data.get("states") if isinstance(data.get("states"), dict) else {}
    entry = {
        "prop_id": prop_id,
        "title": data.get("title") or "",
        "tags": list(data.get("tags") or []),
        "states": list(states.keys()),
        "holdable": bool(data.get("holdable", False)),
    }
    return _with_era(entry, "prop", str(prop_id), data)


def _scan(folder: Path, filename: str, build, *, skip_without_json=()) -> list:
    if not folder.is_dir():
        return []
    items = []
    for child in sorted(folder.iterdir(), key=lambda path: path.name):
        if not child.is_dir():
            continue
        meta = child / filename
        if child.name in skip_without_json and not meta.is_file():
            continue
        data = _load(meta)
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
    vehicles = _scan(
        root / "vehicles", "vehicle.json", _vehicle_entry,
        skip_without_json=VEHICLE_SKIP_UNLESS_JSON,
    )
    scenes.sort(key=lambda item: item["scene_id"])
    characters.sort(key=lambda item: item["char_id"])
    props.sort(key=lambda item: item["prop_id"])
    vehicles.sort(key=lambda item: item["vehicle_id"])
    present_actions = {action for character in characters for action in character["actions"]}
    optional = list(ACTIONS["optional"])
    for name in COMBAT_OPTIONAL:
        if name in present_actions and name not in optional:
            optional.append(name)
    return {
        "schema_version": 1,
        "canvas": dict(CANVAS),
        "scenes": scenes,
        "characters": characters,
        "props": props,
        "vehicles": vehicles,
        "actions": {"required": list(ACTIONS["required"]), "optional": optional},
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
