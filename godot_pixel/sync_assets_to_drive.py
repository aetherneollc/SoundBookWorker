#!/usr/bin/env python3
"""Scan the pixel library and rendered episodes, then sync them to SoundBookCF.

Universes stay isolated: urban, ming, apocalypse, shared (universal sfx and effects),
or a custom slug from ``universe`` / ``world``. The panel stores bytes in R2 and
Google Drive under ``SoundBook/universes/<universe>/...``.

    python godot_pixel/sync_assets_to_drive.py --dry-run
    python godot_pixel/sync_assets_to_drive.py --export-dir ./asset_export
    python godot_pixel/sync_assets_to_drive.py --panel-url https://panel.example --token "$TOKEN"

The panel URL and token also come from ``SOUNDBOOK_PANEL`` (or ``CALLBACK_URL`` ending
in ``/api/callback``) and ``SBMCP_TOKEN`` or ``CALLBACK_TOKEN``. Token values are never printed.

A local ``.sync_assets_cache.json`` remembers sha256 digests so a second run uploads
only files that changed, unless ``--force`` is set.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import asset_era_gate

DEFAULT_LIBRARY = HERE / "library"
DEFAULT_THEMES = HERE / "themes"
DEFAULT_WEAPONS = HERE / "weapons.json"
DEFAULT_LOCK = HERE / "library.lock.json"
DEFAULT_OUTPUT = HERE / "output"
DEFAULT_CACHE = HERE / ".sync_assets_cache.json"

CANON_UNIVERSES = ("urban", "ming", "apocalypse", "shared")
CATEGORIES = ("characters", "weapons", "props", "vehicles", "buildings", "maps", "effects", "sfx")
LEAD_IDS = {"lin_mo", "tao_xuanqing", "apoc_survivor_v3", "apoc_survivor", "ming_soldier_v3", "ming_soldier"}
CREATURE_IDS = {"faceless_clerk"}
EFFECT_IDS = {"talisman_burst", "explosion_pack"}
BUILDING_IDS = {
    "konbini_night", "konbini_dusk", "urban_konbini_night", "cafe_interior", "street_shops_day",
    "wasteland_water_pump", "apoc_highway_outpost", "iso_ming_walled_city", "iso_wasteland_stronghold",
}
BUILDING_TOKENS = ("building", "architecture", "gate", "shop", "wall", "stronghold", "outpost", "konbini", "cafe")
MING_PREFIXES = ("ming_", "qing_", "iso_ming")
APOC_PREFIXES = ("apoc_", "wasteland_", "iso_wasteland")
URBAN_TOKENS = (
    "tao_xuanqing", "faceless_clerk", "snow_street", "flashlight", "peachwood", "elias_dao",
    "classroom", "apartment", "konbini", "yao_claw", "talisman", "seaside", "lin_mo", "luopan",
    "office", "street", "phone", "urban", "cafe", "moto", "jdm",
)
SKIP_WORLD = {"", "universal", "modern"}
WORLD_ALIASES = {
    "urban": "urban",
    "ming": "ming",
    "apocalypse": "apocalypse",
    "shared": "shared",
    "wasteland": "apocalypse",
    "post_apoc": "apocalypse",
    "ming_1644": "ming",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

try:
    from PIL import Image
    NEAREST = getattr(Image, "Resampling", Image).NEAREST
except ImportError:  # preview generation needs Pillow; scanning metadata still works
    Image = None  # type: ignore
    NEAREST = 0


class SyncError(RuntimeError):
    pass


def _slug(value) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().lower().replace(" ", "_").replace("/", "_")
    text = re.sub(r"[^a-z0-9_-]+", "", text).strip("_")
    return text


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _string_list(value) -> list[str]:
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _content_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".mp4": "video/mp4",
        ".json": "application/json; charset=utf-8",
    }.get(suffix, "application/octet-stream")


def canonical_json(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


# ---------------------------------------------------------------- themes and weapons


class ThemeIndex:
    """theme.json membership: asset id -> universes, and sfx filename stem -> universes."""

    def __init__(self) -> None:
        self.members: dict[str, set[str]] = {}
        self.sfx: dict[str, set[str]] = {}

    def add_member(self, asset_id: str, universe: str) -> None:
        token = _slug(asset_id) or str(asset_id or "").strip()
        if token and universe:
            self.members.setdefault(token, set()).add(universe)

    def add_sfx(self, filename: str, universe: str) -> None:
        stem = Path(str(filename)).stem.lower()
        if stem and universe:
            self.sfx.setdefault(stem, set()).add(universe)

    def themes_for(self, asset_id: str) -> set[str]:
        token = Path(str(asset_id or "")).stem.lower()
        found = set(self.members.get(token, ()))
        found |= set(self.sfx.get(token, ()))
        return found

    @classmethod
    def load(cls, themes_dir: Path) -> "ThemeIndex":
        index = cls()
        if not themes_dir.is_dir():
            return index
        for path in sorted(themes_dir.glob("*/theme.json")):
            data = _read_json(path)
            universe = _theme_universe(str(data.get("theme_id") or path.parent.name))
            if not universe:
                continue
            for key in ("scenes", "characters", "props", "vehicles", "buildings"):
                for asset_id in _string_list(data.get(key)):
                    index.add_member(asset_id, universe)
            _collect_wav_names(data.get("sfx"), lambda name: index.add_sfx(name, universe))
        return index


def _theme_universe(theme_id: str) -> str:
    slug = _slug(theme_id)
    if slug in {"modern"}:
        return "urban"
    if slug in {"post_apoc", "apoc", "wasteland"}:
        return "apocalypse"
    if slug in {"ming_1644"}:
        return "ming"
    if slug in {"universal", "shared"}:
        return "shared"
    return slug


def _collect_wav_names(value, emit) -> None:
    if isinstance(value, str) and value.lower().endswith(".wav"):
        emit(value)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_wav_names(item, emit)
    elif isinstance(value, list):
        for item in value:
            _collect_wav_names(item, emit)


def _weapon_matcher(path: Path):
    """True when a prop id contains a weapons.json pattern. Short tokens match a whole segment."""
    compiled: list[list[str]] = []
    named: set[str] = set()
    if path.is_file():
        data = _read_json(path)
        named = {str(key) for key in (data.get("weapons") or {})}
        for row in data.get("match") or []:
            if not isinstance(row, (list, tuple)) or not row:
                continue
            parts = [part.strip().lower() for part in str(row[0]).split("|") if part.strip()]
            if parts:
                compiled.append(parts)

    def matches(asset_id: str) -> bool:
        token = asset_id.lower()
        if token in named:
            return True
        segments = set(token.split("_"))
        for parts in compiled:
            for part in parts:
                if len(part) <= 3:
                    if part in segments:
                        return True
                elif part in token:
                    return True
        return False

    return matches


# ---------------------------------------------------------------- classification


def _explicit_universe(value) -> str | None:
    slug = _slug(value) if isinstance(value, str) else ""
    if not slug or slug in SKIP_WORLD:
        return None
    if slug in WORLD_ALIASES:
        return WORLD_ALIASES[slug]
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", slug):
        return slug
    return None


def _id_universe(asset_id: str) -> str | None:
    token = Path(str(asset_id or "")).stem.lower()
    if not token:
        return None
    for prefix in MING_PREFIXES:
        if token.startswith(prefix) or f"_{prefix}" in f"_{token}":
            return "ming"
    if "matchlock" in token:
        return "ming"
    for prefix in APOC_PREFIXES:
        if token.startswith(prefix) or f"_{prefix}" in f"_{token}":
            return "apocalypse"
    if token.startswith("dramatic_"):
        return "apocalypse"
    for key in URBAN_TOKENS:
        if token == key or key in token:
            return "urban"
    return None


def _prefix_era(asset_id: str) -> str | None:
    lowered = Path(str(asset_id or "")).stem.lower()
    if lowered in asset_era_gate.ERA_BY_ID:
        return asset_era_gate.ERA_BY_ID[lowered]
    if lowered.startswith(("ming_", "qing_", "iso_ming")) or "matchlock" in lowered:
        return "ming_1644"
    if (
        lowered.startswith(("apoc_", "wasteland_", "iso_wasteland", "dramatic_"))
        or lowered in {"explosive_barrel", "assault_rifle", "fpv_hands_rifle", "hands_reload_anim"}
    ):
        return "post_apoc"
    if lowered in {"explosion_pack", "hearth_fire", "hero_portrait_front", "talisman_burst"}:
        return "universal"
    return None


def _is_effect(meta: dict, asset_id: str) -> bool:
    token = Path(asset_id).stem.lower()
    if token in EFFECT_IDS:
        return True
    if str(meta.get("role") or "").lower() == "effect":
        return True
    roles = list(asset_era_gate.ROLE_BY_ID.get(("prop", token)) or [])
    if "effect" in roles:
        return True
    tags = {item.lower() for item in _string_list(meta.get("tags"))}
    return "effect" in tags


def _is_sfx(meta: dict) -> bool:
    return meta.get("kind") == "sfx" or str(meta.get("role") or "").lower() == "audio"


def classify_universe(meta: dict | None, asset_id: str, theme_index: ThemeIndex) -> str:
    """Map one asset onto urban, ming, apocalypse, shared, or a custom universe slug."""
    meta = meta or {}
    stem = Path(str(asset_id or "")).stem
    for key in ("universe", "world"):
        chosen = _explicit_universe(meta.get(key))
        if chosen:
            return chosen
    if _is_sfx(meta):
        hinted = _id_universe(stem)
        if hinted:
            return hinted
        themes = theme_index.themes_for(stem)
        if len(themes) == 1:
            return next(iter(themes))
        return "shared"
    hinted = _id_universe(stem)
    if hinted:
        return hinted
    era = _slug(meta.get("era")) if isinstance(meta.get("era"), str) else ""
    if era not in {"ming_1644", "post_apoc", "modern", "universal", "ming", "apocalypse", "urban"}:
        era = _prefix_era(stem) or ""
    if era in {"ming", "ming_1644"}:
        return "ming"
    if era in {"post_apoc", "apocalypse"}:
        return "apocalypse"
    if era in {"modern", "urban"}:
        return "urban"
    if era == "universal" and _is_effect(meta, stem):
        return "shared"
    themes = theme_index.themes_for(stem)
    if len(themes) == 1:
        return next(iter(themes))
    if len(themes) > 1 and _is_effect(meta, stem):
        return "shared"
    if era == "universal":
        return "urban"
    if len(themes) > 1:
        return "shared"
    return "urban"


def _is_weapon(asset_id: str, meta: dict, weapon_matches) -> bool:
    if str(meta.get("role") or "").lower() == "weapon":
        return True
    if "weapon" in {item.lower() for item in _string_list(meta.get("allowed_roles"))}:
        return True
    roles = list(asset_era_gate.ROLE_BY_ID.get(("prop", asset_id)) or [])
    if "weapon" in roles:
        return True
    return bool(weapon_matches(asset_id))


def _is_vehicle_prop(asset_id: str, meta: dict) -> bool:
    if str(meta.get("role") or "").lower() == "vehicle":
        return True
    roles = list(asset_era_gate.ROLE_BY_ID.get(("prop", asset_id)) or [])
    if "vehicle" in roles:
        return True
    token = asset_id.lower()
    return token.startswith("wasteland_suv_side") or "ming_ferry" in token


def _is_building(asset_id: str, meta: dict) -> bool:
    if str(meta.get("asset_category") or "").lower() == "building":
        return True
    token = asset_id.lower()
    if token in BUILDING_IDS or token.startswith("ming_city_wall"):
        return True
    hay = " ".join([token, *[item.lower() for item in _string_list(meta.get("tags"))]])
    return any(key in hay for key in BUILDING_TOKENS)


def classify_prop_category(asset_id: str, meta: dict, weapon_matches) -> str:
    if _is_effect(meta, asset_id):
        return "effects"
    if _is_weapon(asset_id, meta, weapon_matches):
        return "weapons"
    if _is_vehicle_prop(asset_id, meta):
        return "vehicles"
    if _is_building(asset_id, meta):
        return "buildings"
    return "props"


def _role_blob(meta: dict, asset_id: str) -> str:
    parts = [asset_id]
    for key in ("name", "title", "grade"):
        if meta.get(key):
            parts.append(str(meta[key]))
    parts.extend(_string_list(meta.get("tags")))
    persona = meta.get("persona")
    if isinstance(persona, dict):
        parts.extend(str(value) for value in persona.values())
    elif isinstance(persona, str):
        parts.append(persona)
    return " ".join(parts).lower()


def role_tier(meta: dict, asset_id: str) -> str:
    tags = {item.lower() for item in _string_list(meta.get("tags"))}
    grade = str(meta.get("grade") or "").lower()
    if asset_id in LEAD_IDS or grade == "lead" or "lead" in tags:
        return "lead"
    blob = _role_blob(meta, asset_id)
    if asset_id in CREATURE_IDS or any(word in blob for word in ("monster", "demon", "yao", "creature")):
        return "creature"
    return "support"


def _contract_validator():
    try:
        from asset_pipeline.character_contract import validate
    except Exception:
        return None
    return validate


def character_contract(meta: dict, folder: Path | None) -> dict:
    """Prefer asset_pipeline.character_contract.validate; otherwise schema 2 plus grip variants."""
    validate = _contract_validator()
    if validate is not None:
        try:
            try:
                result = validate(meta, folder)
            except TypeError:
                result = validate(meta)
        except Exception as exc:
            report = _fallback_contract(meta, folder)
            report["error"] = type(exc).__name__
            return report
        if isinstance(result, dict):
            ok = bool(result.get("ok", not result.get("issues")))
            return {"ok": ok, "source": "character_contract", **{k: v for k, v in result.items() if k != "ok"}}
        if isinstance(result, (list, tuple)):
            return {"ok": not list(result), "source": "character_contract", "issues": list(result)}
        return {"ok": bool(result), "source": "character_contract"}
    return _fallback_contract(meta, folder)


def _fallback_contract(meta: dict, folder: Path | None) -> dict:
    try:
        schema_version = int(meta.get("schema_version") or 0)
    except (TypeError, ValueError):
        schema_version = 0
    names: set[str] = set()
    variants = meta.get("variants")
    if isinstance(variants, list):
        names.update(str(item) for item in variants)
    elif isinstance(variants, dict):
        names.update(str(item) for item in variants)
    if folder is not None:
        variant_dir = folder / "variants"
        if variant_dir.is_dir():
            names.update(path.stem for path in variant_dir.glob("*.png"))
    grip_chest = "grip_chest" in names
    grip_forward = "grip_forward" in names
    return {
        "ok": schema_version >= 2 and grip_chest and grip_forward,
        "schema_version": schema_version,
        "grip_chest": grip_chest,
        "grip_forward": grip_forward,
        "source": "fallback",
    }


# ---------------------------------------------------------------- previews


class FileSpec:
    def __init__(self, filename: str, role: str, source: Path | None = None, variant_name: str | None = None, preview_mode: str | None = None):
        self.filename = filename
        self.role = role
        self.source = source
        self.variant_name = variant_name
        self.preview_mode = preview_mode

    def as_dict(self) -> dict:
        payload = {"filename": self.filename, "role": self.role}
        if self.variant_name:
            payload["variant_name"] = self.variant_name
        return payload


def _open_rgba(path: Path):
    if Image is None:
        raise SyncError("Pillow is required to build pixel previews")
    with Image.open(path) as image:
        return image.convert("RGBA")


def _scale_max_width(image, max_width: int = 480):
    width, height = image.size
    if width <= 0 or height <= 0 or width <= max_width:
        return image
    new_height = max(1, int(round(height * (max_width / width))))
    return image.resize((max_width, new_height), NEAREST)


def _idle_frame_box(image, meta: dict) -> tuple[int, int, int, int]:
    cell = meta.get("cell") if isinstance(meta.get("cell"), (list, tuple)) and len(meta.get("cell")) >= 2 else None
    if cell and int(cell[0]) > 0 and int(cell[1]) > 0:
        cell_w, cell_h = int(cell[0]), int(cell[1])
    else:
        cell_w, cell_h = image.size
    row = 0
    actions = meta.get("actions") if isinstance(meta.get("actions"), dict) else {}
    idle = actions.get("idle") if isinstance(actions.get("idle"), dict) else None
    if idle is None and actions:
        idle = next((spec for spec in actions.values() if isinstance(spec, dict) and spec.get("directions")), None)
    directions = (idle or {}).get("directions") if isinstance(idle, dict) else None
    if isinstance(directions, dict):
        side = directions.get("side") if isinstance(directions.get("side"), dict) else directions.get("front")
        if isinstance(side, dict) and isinstance(side.get("row"), int):
            row = side["row"]
    elif isinstance(meta.get("states"), dict) and meta["states"]:
        state = meta["states"].get("default")
        if not isinstance(state, dict):
            state = next((item for item in meta["states"].values() if isinstance(item, dict)), {})
        if isinstance(state, dict) and isinstance(state.get("row"), int):
            row = state["row"]
    left, upper = 0, max(0, row) * cell_h
    right = min(image.size[0], left + cell_w)
    lower = min(image.size[1], upper + cell_h)
    if right <= left or lower <= upper:
        return (0, 0, image.size[0], image.size[1])
    return (left, upper, right, lower)


def render_preview(source: Path, meta: dict | None, mode: str):
    """Crisp nearest-neighbor thumbnail. ``crop3x`` is one idle side frame; ``scene`` caps width at 480."""
    image = _open_rgba(source)
    meta = meta or {}
    if mode == "crop3x":
        frame = image.crop(_idle_frame_box(image, meta))
        return frame.resize((max(1, frame.size[0] * 3), max(1, frame.size[1] * 3)), NEAREST)
    if mode == "review":
        return _scale_max_width(image, 480)
    return _scale_max_width(image, 480)


def _png_bytes(image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def render_file(spec: FileSpec, meta: dict) -> bytes | None:
    try:
        if spec.preview_mode:
            if spec.source is None or not spec.source.is_file() or Image is None:
                return None
            return _png_bytes(render_preview(spec.source, meta, spec.preview_mode))
        if spec.source is None or not spec.source.is_file():
            return None
        return spec.source.read_bytes()
    except (OSError, SyncError, ValueError):
        return None


def _first_file(folder: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        path = folder / name
        if path.is_file():
            return path
    return None


def _pngs_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("*.png") if path.is_file())


def collect_character_files(folder: Path, meta: dict) -> list[FileSpec]:
    files: list[FileSpec] = []
    review = _first_file(folder, ("review_contact.png", "review.png"))
    sheet = folder / "sheet.png"
    variant_dir = folder / "variants"
    variants = sorted(variant_dir.glob("*.png")) if variant_dir.is_dir() else []
    if review is not None:
        files.append(FileSpec("preview.png", "preview", review, preview_mode="review"))
    elif sheet.is_file():
        files.append(FileSpec("preview.png", "preview", sheet, preview_mode="crop3x"))
    elif variants:
        files.append(FileSpec("preview.png", "preview", variants[0], preview_mode="crop3x"))
    if sheet.is_file():
        files.append(FileSpec("sheet.png", "sheet", sheet))
    for path in variants:
        files.append(FileSpec(path.name, "variant", path, variant_name=path.stem))
    return files


def collect_scene_files(folder: Path, meta: dict) -> list[FileSpec]:
    """``bg.png`` becomes the sheet. The preview is that plate scaled to at most 480px wide."""
    files: list[FileSpec] = []
    background = folder / "bg.png"
    if background.is_file():
        files.append(FileSpec("preview.png", "preview", background, preview_mode="scene"))
        files.append(FileSpec("bg.png", "sheet", background))
    else:
        source = _first_file(folder, ("preview.png", "review_contact.png", "review.png"))
        pngs = _pngs_in(folder)
        if source is None and pngs:
            source = pngs[0]
        if source is not None:
            files.append(FileSpec("preview.png", "preview", source, preview_mode="scene"))
    for path in _pngs_in(folder):
        if path.name in {"bg.png", "preview.png"}:
            continue
        role = "occluder" if path.name.startswith("occ_") else "image"
        files.append(FileSpec(path.name, role, path))
    return files


def collect_sprite_files(folder: Path, meta: dict) -> list[FileSpec]:
    files: list[FileSpec] = []
    review = _first_file(folder, ("review_contact.png", "review.png"))
    sheet = folder / "sheet.png" if (folder / "sheet.png").is_file() else None
    pngs = [path for path in _pngs_in(folder) if path.name not in {"preview.png"}]
    variant_dir = folder / "variants"
    variants = sorted(variant_dir.glob("*.png")) if variant_dir.is_dir() else []
    mode = "crop3x" if isinstance(meta.get("cell"), (list, tuple)) else "scene"
    source = review or sheet or (pngs[0] if pngs else (variants[0] if variants else None))
    if review is not None:
        files.append(FileSpec("preview.png", "preview", review, preview_mode="review"))
    elif source is not None:
        files.append(FileSpec("preview.png", "preview", source, preview_mode=mode))
    if sheet is not None:
        files.append(FileSpec("sheet.png", "sheet", sheet))
    for path in pngs:
        if sheet is not None and path == sheet:
            continue
        if review is not None and path == review:
            continue
        files.append(FileSpec(path.name, "image", path))
    for path in variants:
        files.append(FileSpec(path.name, "variant", path, variant_name=path.stem))
    return files


# ---------------------------------------------------------------- inventory


class Asset:
    def __init__(self, asset_id: str, universe: str, category: str, title: str, role: str, folder: Path | None, raw_meta: dict, files: list[FileSpec], tags: list[str], role_tier_name: str | None = None, contract: dict | None = None, linked_categories: list[str] | None = None, present: bool = True):
        self.asset_id = asset_id
        self.universe = universe
        self.category = category
        self.title = title
        self.role = role
        self.folder = folder
        self.raw_meta = raw_meta
        self.files = files
        self.tags = tags
        self.role_tier = role_tier_name
        self.contract = contract
        self.linked_categories = linked_categories or []
        self.present = present

    def payload(self) -> dict:
        body = {
            "asset_id": self.asset_id,
            "title": self.title,
            "universe": self.universe,
            "category": self.category,
            "role": self.role,
            "tags": self.tags,
            "files": [spec.as_dict() for spec in self.files],
            "present": self.present,
            "library": _compact_meta(self.raw_meta),
        }
        if self.role_tier:
            body["role_tier"] = self.role_tier
        if self.contract is not None:
            body["contract"] = self.contract
            # The panel stores contract_ok. The local report keeps the full contract object.
            if isinstance(self.contract, dict):
                if "contract_ok" in self.contract:
                    body["contract_ok"] = bool(self.contract["contract_ok"])
                elif "ok" in self.contract:
                    body["contract_ok"] = bool(self.contract["ok"])
        if self.linked_categories:
            body["linked_categories"] = self.linked_categories
        return body


class Video:
    def __init__(self, video_id: str, path: Path, universe: str, language: str, title: str, size: int, duration: float | None):
        self.video_id = video_id
        self.path = path
        self.universe = universe
        self.language = language
        self.title = title
        self.size = size
        self.duration = duration
        self.filename = path.name

    def payload(self) -> dict:
        body = {
            "video_id": self.video_id,
            "title": self.title,
            "universe": self.universe,
            "language": self.language,
            "filename": self.filename,
            "size": self.size,
            "source": self.path.as_posix(),
        }
        if self.duration is not None:
            body["duration"] = self.duration
            # The panel stores duration_s. Keep duration for local manifests.
            body["duration_s"] = self.duration
        return body


class Inventory:
    def __init__(self, assets: list[Asset], videos: list[Video]):
        self.assets = assets
        self.videos = videos

    def counts(self) -> dict[str, dict[str, int]]:
        totals: dict[str, dict[str, int]] = {}
        for asset in self.assets:
            bucket = totals.setdefault(asset.universe, {category: 0 for category in CATEGORIES})
            bucket[asset.category] = bucket.get(asset.category, 0) + 1
        return totals

    def index(self) -> dict[str, dict[str, set[str]]]:
        found: dict[str, dict[str, set[str]]] = {}
        for asset in self.assets:
            found.setdefault(asset.universe, {}).setdefault(asset.category, set()).add(asset.asset_id)
        return found


def _compact_meta(raw: dict) -> dict:
    kept = {}
    for key, value in raw.items():
        if key == "actions":
            if isinstance(value, dict):
                kept["action_names"] = sorted(str(name) for name in value)
            continue
        try:
            blob = json.dumps(value, ensure_ascii=False)
        except TypeError:
            continue
        if len(blob) > 4000:
            continue
        kept[key] = value
    return kept


def _title_of(meta: dict, asset_id: str) -> str:
    for key in ("title", "name"):
        if isinstance(meta.get(key), str) and meta[key].strip():
            return meta[key].strip()
    return asset_id


def _folder_has_images(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    for path in folder.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES and not any(part.startswith(".") for part in path.relative_to(folder).parts):
            return True
    return False


def _remember(assets: list[Asset], asset: Asset) -> None:
    for existing in assets:
        if (existing.universe, existing.category, existing.asset_id) == (asset.universe, asset.category, asset.asset_id):
            names = {spec.filename for spec in existing.files}
            for spec in asset.files:
                if spec.filename not in names:
                    existing.files.append(spec)
                    names.add(spec.filename)
            existing.present = existing.present or asset.present
            return
    assets.append(asset)


def _iter_asset_dirs(root: Path):
    if not root.is_dir():
        return
    for folder in sorted(path for path in root.iterdir() if path.is_dir() and not path.name.startswith((".", "_"))):
        yield folder


def scan_library(library: Path = DEFAULT_LIBRARY, themes_dir: Path = DEFAULT_THEMES, weapons_path: Path = DEFAULT_WEAPONS, lock_path: Path = DEFAULT_LOCK) -> Inventory:
    """Classify every character, prop, scene, vehicle, closeup, and sfx under ``library``."""
    themes = ThemeIndex.load(themes_dir)
    weapon_matches = _weapon_matcher(weapons_path)
    assets: list[Asset] = []
    for folder in _iter_asset_dirs(library / "characters"):
        meta = _read_json(folder / "character.json")
        if not meta and not _folder_has_images(folder):
            continue
        asset_id = str(meta.get("char_id") or folder.name)
        universe = classify_universe(meta, asset_id, themes)
        _remember(assets, Asset(
            asset_id, universe, "characters", _title_of(meta, asset_id), "cast", folder, meta,
            collect_character_files(folder, meta), _string_list(meta.get("tags")),
            role_tier(meta, asset_id), character_contract(meta, folder),
        ))
    for folder in _iter_asset_dirs(library / "props"):
        meta = _read_json(folder / "prop.json")
        if not meta and not (folder / "sheet.png").is_file():
            continue
        asset_id = str(meta.get("prop_id") or folder.name)
        universe = classify_universe(meta, asset_id, themes)
        category = classify_prop_category(asset_id, meta, weapon_matches)
        role = {"weapons": "weapon", "vehicles": "vehicle", "effects": "effect", "buildings": "building"}.get(category, "prop")
        _remember(assets, Asset(
            asset_id, universe, category, _title_of(meta, asset_id), role, folder, meta,
            collect_sprite_files(folder, meta), _string_list(meta.get("tags")),
        ))
    for folder in _iter_asset_dirs(library / "scenes"):
        meta = _read_json(folder / "scene.json")
        if not meta and not (folder / "bg.png").is_file():
            continue
        asset_id = str(meta.get("scene_id") or folder.name)
        universe = classify_universe(meta, asset_id, themes)
        files = collect_scene_files(folder, meta)
        tags = _string_list(meta.get("tags"))
        building = _is_building(asset_id, meta)
        _remember(assets, Asset(
            asset_id, universe, "maps", _title_of(meta, asset_id), "scene", folder, meta, list(files), tags,
            linked_categories=["buildings"] if building else [],
        ))
        if building:
            _remember(assets, Asset(
                asset_id, universe, "buildings", _title_of(meta, asset_id), "building", folder, meta, list(files), tags,
                linked_categories=["maps"],
            ))
    for folder in _iter_asset_dirs(library / "vehicles"):
        meta_path = folder / "vehicle.json"
        images = _folder_has_images(folder)
        if not meta_path.is_file() and not images:
            continue
        meta = _read_json(meta_path)
        asset_id = str(meta.get("vehicle_id") or folder.name)
        universe = classify_universe(meta, asset_id, themes)
        _remember(assets, Asset(
            asset_id, universe, "vehicles", _title_of(meta, asset_id), "vehicle", folder, meta,
            collect_sprite_files(folder, meta), _string_list(meta.get("tags")),
        ))
    for folder in _iter_asset_dirs(library / "closeups"):
        meta = _read_json(folder / "closeup.json")
        if not meta and not _folder_has_images(folder):
            continue
        asset_id = str(meta.get("closeup_id") or folder.name)
        universe = classify_universe(meta, asset_id, themes)
        tags = _string_list(meta.get("tags"))
        if "closeup" not in {tag.lower() for tag in tags}:
            tags.append("closeup")
        _remember(assets, Asset(
            asset_id, universe, "effects", _title_of(meta, asset_id), "effect", folder, meta,
            collect_sprite_files(folder, meta), tags,
        ))
    for asset_id, path, meta in _scan_sfx(library, themes, weapons_path, lock_path):
        universe = classify_universe(meta, asset_id, themes)
        files = [FileSpec(path.name, "audio", path)] if path is not None and path.is_file() else []
        _remember(assets, Asset(
            asset_id, universe, "sfx", asset_id.replace("_", " "), "audio", path.parent if path else None,
            meta, files, ["sfx"], present=bool(files),
        ))
    return Inventory(assets, [])


def _scan_sfx(library: Path, themes: ThemeIndex, weapons_path: Path, lock_path: Path) -> list[tuple[str, Path | None, dict]]:
    """Wav files on disk, plus names declared by themes, weapons.json, and the library lock."""
    found: dict[str, Path | None] = {}
    sfx_root = library / "sfx"
    if sfx_root.is_dir():
        for path in sorted(sfx_root.rglob("*.wav")):
            if any(part.startswith((".", "_")) for part in path.relative_to(sfx_root).parts):
                continue
            found[path.stem.lower()] = path
    declared: dict[str, set[str]] = {stem: set(universes) for stem, universes in themes.sfx.items()}

    def declare(filename: str, universe: str | None = None) -> None:
        stem = Path(filename).stem.lower()
        if not stem:
            return
        found.setdefault(stem, None)
        local = sfx_root / Path(filename).name
        if local.is_file():
            found[stem] = local
        if universe:
            declared.setdefault(stem, set()).add(universe)

    for stem in list(themes.sfx):
        declare(f"{stem}.wav")
    if weapons_path.is_file():
        _collect_wav_names(_read_json(weapons_path), lambda name: declare(name))
    if lock_path.is_file():
        lock = _read_json(lock_path)
        for pack in (lock.get("packs") or {}).values():
            for rel in (pack.get("files") or {}):
                norm = str(rel).replace("\\", "/")
                if "/sfx/" in norm and norm.lower().endswith(".wav"):
                    declare(Path(norm).name)
    rows = []
    for stem in sorted(found):
        path = found[stem]
        filename = path.name if path is not None else f"{stem}.wav"
        meta = {"kind": "sfx", "role": "audio", "filename": filename, "themes": sorted(declared.get(stem, ())), "present": path is not None and path.is_file()}
        rows.append((stem, path, meta))
    return rows


# ---------------------------------------------------------------- videos


def split_language(stem: str) -> tuple[str, str]:
    """Return ``(title_stem, language)``. ``urban_pilot_ep1`` with no suffix is zh; anything else defaults to en."""
    for suffix, language in (("_zh", "zh"), ("_ja", "ja"), ("_ko", "ko"), ("_en", "en")):
        if stem.lower().endswith(suffix):
            return stem[: -len(suffix)], language
    if stem == "urban_pilot_ep1":
        return stem, "zh"
    return stem, "en"


def _match_video_universe(text: str) -> str | None:
    token = text.lower().replace("-", "_")
    if token.startswith(("ming_", "qing_")) or "_ming_" in f"_{token}" or "_qing_" in f"_{token}":
        return "ming"
    if (
        token.startswith(("apoc_", "wasteland_", "apocalypse", "iso_wasteland"))
        or "_apoc_" in f"_{token}"
        or "_wasteland_" in f"_{token}"
        or "apocalypse" in token
    ):
        return "apocalypse"
    if token == "urban" or token.startswith("urban_") or "urban_pilot" in token or "_urban_" in f"_{token}":
        return "urban"
    return None


def infer_video_universe(path: Path | str) -> str:
    """Read the file name first, then parent folders. Unmatched renders stay in ``shared``."""
    candidate = path if isinstance(path, Path) else Path(str(path))
    texts = [candidate.stem]
    texts.extend(reversed(candidate.parts[:-1]))
    for text in texts:
        found = _match_video_universe(str(text))
        if found:
            return found
    return "shared"


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def _bundled_ffmpeg() -> str | None:
    """imageio-ffmpeg ships ``ffmpeg`` (no ``ffprobe``). That binary extracts frames and prints Duration."""
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except Exception:
        return None
    try:
        bundled = get_ffmpeg_exe()
    except Exception:
        return None
    if bundled and Path(str(bundled)).is_file():
        return str(bundled)
    return None


def resolve_ffmpeg() -> str | None:
    """``ffmpeg`` on PATH, otherwise ``imageio_ffmpeg.get_ffmpeg_exe()``."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    return _bundled_ffmpeg()


def resolve_ffprobe() -> str | None:
    return shutil.which("ffprobe")


def _parse_duration_text(text: str) -> float | None:
    """Read ``Duration: HH:MM:SS.xx`` from ``ffmpeg -i`` stderr."""
    match = _DURATION_RE.search(text or "")
    if not match:
        return None
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return round(hours * 3600 + minutes * 60 + seconds, 3)


def _probe_with_ffprobe(ffprobe: str, path: Path) -> float | None:
    try:
        done = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=20, check=False,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    try:
        return round(float((done.stdout or "").strip()), 3)
    except ValueError:
        return None


def _probe_with_ffmpeg(ffmpeg: str, path: Path) -> float | None:
    """``ffmpeg -i`` prints the duration and exits non-zero because it is not writing a file."""
    try:
        done = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, timeout=30, check=False,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _parse_duration_text(f"{done.stderr or ''}\n{done.stdout or ''}")


def probe_duration(path: Path) -> float | None:
    """Seconds from ffprobe, or from bundled/PATH ffmpeg stderr when ffprobe is absent."""
    ffprobe = resolve_ffprobe()
    if ffprobe:
        probed = _probe_with_ffprobe(ffprobe, path)
        if probed is not None:
            return probed
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return None
    return _probe_with_ffmpeg(ffmpeg, path)


def _poster_commands(ffmpeg: str, video: Path, dest: Path) -> list[list[str]]:
    """Scaled neighbor frame first; plain ``-vframes 1`` if that filter is rejected."""
    commands: list[list[str]] = []
    for timestamp in ("2", "0"):
        commands.append([
            ffmpeg, "-y", "-ss", timestamp, "-i", str(video),
            "-frames:v", "1", "-vf", r"scale=min(480\,iw):-1:flags=neighbor", str(dest),
        ])
        commands.append([
            ffmpeg, "-y", "-ss", timestamp, "-i", str(video), "-vframes", "1", str(dest),
        ])
    return commands


def extract_poster(video: Path, dest: Path) -> bool:
    """Grab one frame at about 2 seconds. Missing ffmpeg or a short file is not an error."""
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    for command in _poster_commands(ffmpeg, video, dest):
        try:
            done = subprocess.run(command, capture_output=True, timeout=60, check=False)
        except OSError:
            return False
        except subprocess.TimeoutExpired:
            if dest.exists():
                dest.unlink(missing_ok=True)
            continue
        if done.returncode == 0 and dest.is_file() and dest.stat().st_size > 8:
            return True
        if dest.exists():
            dest.unlink(missing_ok=True)
    return False


def poster_bytes(video: Path) -> bytes | None:
    with tempfile.TemporaryDirectory(prefix="sync-poster-") as scratch:
        dest = Path(scratch) / "poster.png"
        if not extract_poster(video, dest):
            return None
        return dest.read_bytes()


def scan_videos(output_dir: Path) -> list[Video]:
    """Find ``*.mp4`` files and infer universe, language, title, size, and duration."""
    if not output_dir.is_dir():
        return []
    videos = []
    seen: set[str] = set()
    for path in sorted(output_dir.rglob("*.mp4")):
        relative_parts = path.relative_to(output_dir).parts
        if any(part.startswith((".", "_")) or part.lower() in {"shot_cache", "cache", "tmp", "temp"} for part in relative_parts):
            continue
        video_id = path.stem
        if video_id in seen:
            video_id = f"{video_id}_{_sha256_bytes(str(path).encode('utf-8'))[:8]}"
        seen.add(video_id)
        base, language = split_language(path.stem)
        videos.append(Video(
            video_id=video_id,
            path=path,
            universe=infer_video_universe(path),
            language=language,
            title=base.replace("_", " ").strip() or path.stem,
            size=path.stat().st_size,
            duration=probe_duration(path),
        ))
    return videos


# ---------------------------------------------------------------- export, cache, upload


def export_inventory(inventory: Inventory, export_dir: Path) -> Path:
    """Write ``universes/<universe>/<category>/<id>/`` plus ``manifest.json``."""
    export_dir.mkdir(parents=True, exist_ok=True)
    manifest_assets = []
    for asset in inventory.assets:
        folder = export_dir / "universes" / asset.universe / asset.category / asset.asset_id
        folder.mkdir(parents=True, exist_ok=True)
        written = []
        for spec in asset.files:
            data = render_file(spec, asset.raw_meta)
            if not data:
                continue
            target = folder / "variants" / spec.filename if spec.role == "variant" else folder / spec.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            written.append(spec.as_dict())
        payload = asset.payload()
        payload["files"] = written or payload["files"]
        (folder / "meta.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest_assets.append({
            "universe": asset.universe,
            "category": asset.category,
            "asset_id": asset.asset_id,
            "title": asset.title,
            "role": asset.role,
            "role_tier": asset.role_tier,
            "files": written,
        })
    manifest_videos = []
    for video in inventory.videos:
        folder = export_dir / "videos" / video.video_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "meta.json").write_text(json.dumps(video.payload(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        target = folder / video.filename
        if video.path.is_file() and video.path.resolve() != target.resolve():
            shutil.copyfile(video.path, target)
        poster = poster_bytes(video.path)
        if poster:
            (folder / "poster.png").write_bytes(poster)
        manifest_videos.append(video.payload())
    manifest = {
        "counts": inventory.counts(),
        "videos": len(inventory.videos),
        "assets": manifest_assets,
        "video_items": manifest_videos,
    }
    destination = export_dir / "manifest.json"
    destination.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


class SyncCache:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, str] = {}
        if path.is_file():
            loaded = _read_json(path)
            self.data = {str(key): str(value) for key, value in loaded.items()}

    def same(self, key: str, digest: str) -> bool:
        return self.data.get(key) == digest

    def remember(self, key: str, digest: str) -> None:
        self.data[key] = digest
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(self.data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(self.path)


class PanelClient:
    """PUT asset and video bytes to the SoundBook panel. The bearer token is never logged."""

    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/")
        self.token = token

    def put_bytes(self, url: str, data: bytes, content_type: str) -> None:
        digest = _sha256_bytes(data)
        last: Exception | None = None
        for attempt in range(1, 4):
            request = urllib.request.Request(
                url,
                data=data,
                method="PUT",
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": content_type,
                    "User-Agent": "sync-assets/1",
                    "X-Content-SHA256": digest,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=180) as response:
                    response.read()
                return
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:180]
                if exc.code < 500 or attempt == 3:
                    raise SyncError(f"panel answered {exc.code}: {detail}") from exc
                last = exc
            except (OSError, http.client.HTTPException) as exc:
                last = exc
                if attempt == 3:
                    raise SyncError(f"could not reach the panel: {exc}") from exc
            time.sleep(0.25 * attempt)
        raise SyncError(f"could not reach the panel: {last}")


def _quote(segment: str) -> str:
    return urllib.parse.quote(segment, safe="")


def asset_file_url(panel: str, asset: Asset, spec: FileSpec) -> str:
    query = {"role": spec.role}
    if spec.variant_name:
        query["variant_name"] = spec.variant_name
    path = "/".join([
        "api/universes", _quote(asset.universe), "assets", _quote(asset.category), _quote(asset.asset_id), "file", _quote(spec.filename),
    ])
    return f"{panel.rstrip('/')}/{path}?{urllib.parse.urlencode(query)}"


def asset_meta_url(panel: str, asset: Asset) -> str:
    path = "/".join(["api/universes", _quote(asset.universe), "assets", _quote(asset.category), _quote(asset.asset_id)])
    return f"{panel.rstrip('/')}/{path}"


def video_file_url(panel: str, video_id: str, filename: str, role: str) -> str:
    path = "/".join(["api/drive-videos", _quote(video_id), "file", _quote(filename)])
    return f"{panel.rstrip('/')}/{path}?{urllib.parse.urlencode({'role': role})}"


def video_meta_url(panel: str, video_id: str) -> str:
    return f"{panel.rstrip('/')}/api/drive-videos/{_quote(video_id)}"


def sync_inventory(inventory: Inventory, client: PanelClient, cache: SyncCache, force: bool = False) -> dict[str, int]:
    """Upload metadata and files. Unchanged sha256 keys already in ``cache`` are skipped."""
    uploaded = 0
    skipped = 0

    def send(key: str, url: str, data: bytes, content_type: str) -> None:
        nonlocal uploaded, skipped
        digest = _sha256_bytes(data)
        if not force and cache.same(key, digest):
            skipped += 1
            return
        client.put_bytes(url, data, content_type)
        cache.remember(key, digest)
        uploaded += 1

    panel = client.base
    for asset in inventory.assets:
        body = canonical_json(asset.payload())
        send(f"asset/{asset.universe}/{asset.category}/{asset.asset_id}/meta", asset_meta_url(panel, asset), body, "application/json; charset=utf-8")
        for spec in asset.files:
            data = render_file(spec, asset.raw_meta)
            if data is None:
                continue
            send(
                f"asset/{asset.universe}/{asset.category}/{asset.asset_id}/{spec.filename}",
                asset_file_url(panel, asset, spec),
                data,
                _content_type(spec.filename),
            )
    for video in inventory.videos:
        body = canonical_json(video.payload())
        send(f"video/{video.video_id}/meta", video_meta_url(panel, video.video_id), body, "application/json; charset=utf-8")
        if video.path.is_file():
            send(f"video/{video.video_id}/{video.filename}", video_file_url(panel, video.video_id, video.filename, "video"), video.path.read_bytes(), "video/mp4")
        poster = poster_bytes(video.path)
        if poster:
            send(f"video/{video.video_id}/poster.png", video_file_url(panel, video.video_id, "poster.png", "poster"), poster, "image/png")
    return {"uploaded": uploaded, "skipped": skipped}


def summary_lines(inventory: Inventory) -> list[str]:
    counts = inventory.counts()
    lines = ["inventory"]
    names = sorted(counts, key=lambda name: ({"urban": 0, "ming": 1, "apocalypse": 2, "shared": 3}.get(name, 9), name))
    for universe in names:
        parts = [f"{category}={counts[universe].get(category, 0)}" for category in CATEGORIES if counts[universe].get(category, 0)]
        total = sum(counts[universe].values())
        lines.append(f"  {universe}: {total} ({', '.join(parts)})")
    if not names:
        lines.append("  (empty)")
    lines.append(f"videos: {len(inventory.videos)}")
    grouped: dict[str, dict[str, int]] = {}
    for video in inventory.videos:
        grouped.setdefault(video.universe, {})
        grouped[video.universe][video.language] = grouped[video.universe].get(video.language, 0) + 1
    for universe in sorted(grouped, key=lambda name: ({"urban": 0, "ming": 1, "apocalypse": 2, "shared": 3}.get(name, 9), name)):
        languages = ", ".join(f"{language}={grouped[universe][language]}" for language in sorted(grouped[universe]))
        total = sum(grouped[universe].values())
        lines.append(f"  {universe}: {total} ({languages})")
    if inventory.videos and resolve_ffprobe() is None and resolve_ffmpeg() is None:
        lines.append("  duration: ffprobe not available")
    if inventory.videos and resolve_ffmpeg() is None:
        lines.append("  poster: ffmpeg not available")
    return lines


def resolve_panel(explicit: str | None) -> str:
    panel = (explicit or os.environ.get("SOUNDBOOK_PANEL") or "").strip()
    if not panel:
        callback = os.environ.get("CALLBACK_URL", "").strip()
        if callback.endswith("/api/callback"):
            panel = callback[: -len("/api/callback")]
    return panel.rstrip("/")


def resolve_token(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    return os.environ.get("SBMCP_TOKEN", "").strip() or os.environ.get("CALLBACK_TOKEN", "").strip()


def build_inventory(library: Path, output_dir: Path, themes_dir: Path, weapons_path: Path, lock_path: Path) -> Inventory:
    inventory = scan_library(library, themes_dir, weapons_path, lock_path)
    inventory.videos = scan_videos(output_dir)
    return inventory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, default=DEFAULT_LIBRARY)
    parser.add_argument("--themes", type=Path, default=DEFAULT_THEMES)
    parser.add_argument("--weapons", type=Path, default=DEFAULT_WEAPONS)
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT, help="rendered episode mp4s, searched recursively")
    parser.add_argument("--panel-url", default=None)
    parser.add_argument("--token", default=None, help="bearer token; prefer the environment so it stays out of shell history")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--dry-run", action="store_true", help="print inventory counts and upload nothing")
    parser.add_argument("--export-dir", type=Path, default=None, help="write universes/<universe>/<category>/<id>/ and manifest.json")
    parser.add_argument("--force", action="store_true", help="upload even when the sha256 cache matches")
    args = parser.parse_args(argv)
    try:
        inventory = build_inventory(args.library, args.output_dir, args.themes, args.weapons, args.lock)
        if args.export_dir:
            export_inventory(inventory, args.export_dir)
            print(f"exported {len(inventory.assets)} assets, {len(inventory.videos)} videos")
        if args.dry_run:
            for line in summary_lines(inventory):
                print(line)
            print("dry-run: no uploads")
            return 0
        panel = resolve_panel(args.panel_url)
        token = resolve_token(args.token)
        if not panel or not token:
            if args.export_dir:
                for line in summary_lines(inventory):
                    print(line)
                return 0
            print("panel url and token are required (flags or SOUNDBOOK_PANEL / SBMCP_TOKEN / CALLBACK_TOKEN)", file=sys.stderr)
            return 2
        result = sync_inventory(inventory, PanelClient(panel, token), SyncCache(args.cache), force=args.force)
        print(f"uploaded {result['uploaded']}, skipped {result['skipped']}")
        return 0
    except SyncError as exc:
        print(f"sync_assets: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
