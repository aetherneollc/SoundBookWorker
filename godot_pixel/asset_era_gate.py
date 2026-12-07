#!/usr/bin/env python3
"""Cross-era isolation for pixel scenes, characters, props, and vehicles.

Ming stories may only use late-Ming and universal assets. Apocalypse stories
may use wasteland, modern, and universal assets. Modern / urban stories stay
in the modern and universal set. ``explosive_barrel`` is wasteland ordnance
and is never universal.
"""

from __future__ import annotations

import json
from pathlib import Path

ERAS = ("ming_1644", "post_apoc", "modern", "universal")

THEME_ALLOWED_ERAS = {
    "ming": frozenset({"ming_1644", "universal"}),
    "apocalypse": frozenset({"post_apoc", "modern", "universal"}),
    "modern": frozenset({"modern", "universal"}),
    "urban": frozenset({"modern", "universal"}),
}

WORLD_FOR_ERA = {
    "ming_1644": "ming",
    "post_apoc": "apocalypse",
    "modern": "modern",
    "universal": "universal",
}

# Explicit era for every asset currently shipped in library/.
# Prefix rules below only cover ids that are added later.
ERA_BY_ID = {
    # Scenes — late Ming.
    "ming_city_wall_rain": "ming_1644",
    "ming_river_dock": "ming_1644",
    "ming_street_night": "ming_1644",
    "iso_ming_walled_city": "ming_1644",
    # Scenes — wasteland.
    "apoc_highway_outpost": "post_apoc",
    "apoc_ruined_street": "post_apoc",
    "iso_wasteland_stronghold": "post_apoc",
    "dramatic_firelight_hands": "post_apoc",
    "dramatic_gunpoint_standoff": "post_apoc",
    # Scenes — contemporary.
    "apartment_room_day": "modern",
    "apartment_room_night": "modern",
    "cafe_interior": "modern",
    "classroom_day": "modern",
    "corridor_office": "modern",
    "desert_grand_highway": "modern",
    "konbini_dusk": "modern",
    "konbini_night": "modern",
    "mountain_pass_vista": "modern",
    "office_night": "modern",
    "office_open_day": "modern",
    "seaside_road_day": "modern",
    "snow_street": "modern",
    "street_shops_day": "modern",
    "urban_konbini_night": "modern",
    "urban_snow_highway": "modern",
    # Characters.
    "ming_raider": "ming_1644",
    "ming_soldier": "ming_1644",
    "qing_bannerman": "ming_1644",
    "apoc_raider": "post_apoc",
    "apoc_survivor": "post_apoc",
    "apoc_survivor_v3": "post_apoc",
    "raincoat_biker": "post_apoc",
    "lin_raincoat": "modern",
    "lin_raincoat_adult": "modern",
    "moto_rider": "modern",
    # Props — late Ming.
    "matchlock_gun": "ming_1644",
    "ming_fire_brazier": "ming_1644",
    "ming_saber": "ming_1644",
    "ming_wooden_barricade": "ming_1644",
    # Props — wasteland ordnance. explosive_barrel is never universal.
    "assault_rifle": "post_apoc",
    "explosive_barrel": "post_apoc",
    "fpv_hands_rifle": "post_apoc",
    "hands_reload_anim": "post_apoc",
    # Props — usable in every era.
    "explosion_pack": "universal",
    "hearth_fire": "universal",
    "hero_portrait_front": "universal",
    # Props — contemporary.
    "access_card": "modern",
    "bouquet": "modern",
    "briefcase": "modern",
    "cardboard_box": "modern",
    "cat": "modern",
    "coffee_cup": "modern",
    "convenience_bag": "modern",
    "delivery_box": "modern",
    "document_folder": "modern",
    "envelope": "modern",
    "flashlight": "modern",
    "key_ring": "modern",
    "laptop": "modern",
    "mug": "modern",
    "phone_handset": "modern",
    "soda_can": "modern",
    "sport_moto": "modern",
    "street_bench": "modern",
    "trash_can": "modern",
    "umbrella": "modern",
    "vending_machine": "modern",
    "voice_recorder": "modern",
    # Vehicles.
    "cruiser_moto": "modern",
    "jdm_coupe": "modern",
    "offroad_suv": "modern",
}

ROLE_BY_ID = {
    ("prop", "ming_wooden_barricade"): ["cover", "obstacle", "destructible"],
    ("prop", "ming_fire_brazier"): ["light_source", "destructible", "prop"],
    ("prop", "ming_saber"): ["weapon", "held"],
    ("prop", "matchlock_gun"): ["weapon", "held"],
    ("prop", "assault_rifle"): ["weapon", "held"],
    ("prop", "explosive_barrel"): ["cover", "obstacle", "destructible"],
    ("prop", "explosion_pack"): ["effect"],
    ("prop", "hearth_fire"): ["light_source", "effect"],
    ("prop", "hero_portrait_front"): ["portrait"],
    ("prop", "fpv_hands_rifle"): ["overlay", "weapon"],
    ("prop", "hands_reload_anim"): ["overlay"],
    ("prop", "sport_moto"): ["vehicle", "prop"],
}

_KIND_FILES = {
    "scene": ("scenes", "scene.json"),
    "character": ("characters", "character.json"),
    "prop": ("props", "prop.json"),
    "vehicle": ("vehicles", "vehicle.json"),
}


def allowed_eras_for_theme(theme_id: str) -> frozenset[str]:
    key = (theme_id or "").strip().lower()
    if key in {"apoc", "post_apoc"}:
        key = "apocalypse"
    elif key in {"ming_1644"}:
        key = "ming"
    return THEME_ALLOWED_ERAS.get(key, THEME_ALLOWED_ERAS["modern"])


def _era_for(asset_id: str) -> str:
    token = (asset_id or "").strip()
    if token in ERA_BY_ID:
        return ERA_BY_ID[token]
    lowered = token.lower()
    if (
        lowered.startswith("ming_")
        or lowered.startswith("qing_")
        or lowered.startswith("iso_ming")
        or "matchlock" in lowered
    ):
        return "ming_1644"
    if (
        lowered.startswith("apoc_")
        or lowered.startswith("iso_wasteland")
        or lowered.startswith("dramatic_")
        or lowered in {"explosive_barrel", "assault_rifle", "fpv_hands_rifle", "hands_reload_anim"}
    ):
        return "post_apoc"
    if lowered in {"explosion_pack", "hearth_fire", "hero_portrait_front"}:
        return "universal"
    return "modern"


def _roles_for(kind: str, asset_id: str, meta: dict | None) -> list[str]:
    special = ROLE_BY_ID.get((kind, asset_id))
    if special:
        return list(special)
    if kind == "scene":
        return ["scene"]
    if kind == "character":
        return ["cast"]
    if kind == "vehicle":
        return ["vehicle"]
    if isinstance(meta, dict) and meta.get("holdable") is True:
        return ["prop", "held"]
    if isinstance(meta, dict) and str(meta.get("role") or "") == "weapon":
        return ["weapon", "held"]
    return ["prop"]


def _empty_tags() -> dict:
    return {
        "era": "",
        "world": "",
        "style_tier": "",
        "allowed_roles": [],
        "deprecated": False,
    }


def _tags_complete(tags: dict) -> bool:
    return (
        tags.get("era") in ERAS
        and isinstance(tags.get("world"), str)
        and bool(tags.get("world"))
        and isinstance(tags.get("style_tier"), str)
        and bool(tags.get("style_tier"))
        and isinstance(tags.get("allowed_roles"), list)
        and bool(tags.get("allowed_roles"))
        and isinstance(tags.get("deprecated"), bool)
    )


def infer_asset_tags(kind: str, asset_id: str, meta: dict | None = None) -> dict:
    """Return era, world, style tier, roles, and deprecation for one asset."""
    if isinstance(meta, dict) and meta.get("untagged") is True:
        tags = _empty_tags()
        tags["deprecated"] = bool(meta.get("deprecated"))
        return tags
    token = str(asset_id or "").strip()
    if not token:
        return _empty_tags()

    era = _era_for(token)
    if isinstance(meta, dict) and meta.get("era") in ERAS:
        era = str(meta["era"])
    world = WORLD_FOR_ERA[era]
    if isinstance(meta, dict) and isinstance(meta.get("world"), str) and meta["world"].strip():
        world = meta["world"].strip()
    style_tier = "production_v2"
    if isinstance(meta, dict) and isinstance(meta.get("style_tier"), str) and meta["style_tier"].strip():
        style_tier = meta["style_tier"].strip()
    if (
        isinstance(meta, dict)
        and isinstance(meta.get("allowed_roles"), list)
        and meta["allowed_roles"]
        and all(isinstance(role, str) and role.strip() for role in meta["allowed_roles"])
    ):
        allowed_roles = [role.strip() for role in meta["allowed_roles"]]
    else:
        allowed_roles = _roles_for(kind, token, meta if isinstance(meta, dict) else None)
    deprecated = bool(meta.get("deprecated")) if isinstance(meta, dict) and "deprecated" in meta else False
    return {
        "era": era,
        "world": world,
        "style_tier": style_tier,
        "allowed_roles": allowed_roles,
        "deprecated": deprecated,
    }


def _format_issue(shot_id: str, kind: str, asset_id: str, reason: str) -> str:
    ref = f"{kind}:{asset_id}"
    prefix = f"{shot_id} " if shot_id else ""
    return f"{prefix}{ref} {reason}"


def validate_asset_for_theme(
    theme_id: str,
    kind: str,
    asset_id: str,
    meta: dict | None = None,
    shot_id: str = "",
    mode: str = "production",
) -> list[str]:
    """Return era, deprecation, and missing-tag errors for one asset."""
    tags = infer_asset_tags(kind, asset_id, meta)
    token = str(asset_id or "").strip()
    if not _tags_complete(tags):
        if mode == "production":
            return [_format_issue(shot_id, kind, token, "missing era tags")]
        return []
    errors: list[str] = []
    if tags["deprecated"] and mode == "production":
        errors.append(_format_issue(shot_id, kind, token, "deprecated asset is blocked"))
    allowed = allowed_eras_for_theme(theme_id)
    if tags["era"] not in allowed:
        allowed_text = ", ".join(sorted(allowed))
        errors.append(
            _format_issue(
                shot_id,
                kind,
                token,
                f"era mismatch: {tags['era']} is not allowed for theme {theme_id} (allowed {allowed_text})",
            )
        )
    return errors


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _library_meta(library_root: Path, kind: str, asset_id: str) -> dict | None:
    pair = _KIND_FILES.get(kind)
    if pair is None or not asset_id:
        return None
    folder, filename = pair
    return _read_json(library_root / folder / asset_id / filename)


def _string_ids(value) -> list[str]:
    found: list[str] = []
    if isinstance(value, str) and value.strip():
        found.append(value.strip())
    elif isinstance(value, list):
        for item in value:
            found.extend(_string_ids(item if not isinstance(item, dict) else item.get("prop_id") or item.get("id")))
    elif isinstance(value, dict):
        for key in value:
            if isinstance(key, str) and key.strip():
                found.append(key.strip())
    return [item for item in found if item]


def _variant_ids(member: dict, char_id: str, library_root: Path) -> list[str]:
    found: list[str] = []
    for key in ("variants", "variant", "weapon", "held_prop", "held_props", "muzzle_prop"):
        found.extend(_string_ids(member.get(key)))
    meta = _library_meta(library_root, "character", char_id) or {}
    found.extend(_string_ids(meta.get("variants")))
    if isinstance(meta.get("muzzle_prop"), str):
        found.append(meta["muzzle_prop"].strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for item in found:
        if item and item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _ambient_prop_ids(library_root: Path, scene_id: str, shot: dict) -> list[str]:
    found: list[str] = []
    for source in (_library_meta(library_root, "scene", scene_id) or {}, shot):
        ambient = source.get("ambient") if isinstance(source, dict) else None
        if not isinstance(ambient, list):
            continue
        for item in ambient:
            if not isinstance(item, dict):
                continue
            if item.get("type") in {None, "prop"} and isinstance(item.get("prop_id"), str):
                found.append(item["prop_id"].strip())
            elif item.get("kind") == "prop" and isinstance(item.get("prop_id"), str):
                found.append(item["prop_id"].strip())
    return [item for item in found if item]


def _iter_members(value):
    if isinstance(value, dict):
        for key, member in value.items():
            if isinstance(member, dict):
                yield str(key), member
            elif isinstance(member, str) and member.strip():
                yield str(key), {"id": member.strip()}
    elif isinstance(value, list):
        for index, member in enumerate(value):
            if isinstance(member, dict):
                yield str(member.get("id") or index), member
            elif isinstance(member, str) and member.strip():
                yield str(index), {"id": member.strip()}


def _prop_id_of(member: dict) -> str:
    for key in ("prop_id", "vehicle_id", "asset_id"):
        value = member.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    nested = member.get("id")
    if isinstance(nested, str) and nested.strip() and "prop_id" not in member:
        return ""
    return ""


def validate_stage_assets(
    stage_or_spec: dict,
    theme_id: str,
    library_root: Path,
    mode: str = "production",
) -> list[str]:
    """Validate cast, props, scenes, and vehicles used by a stage or story spec."""
    if not isinstance(stage_or_spec, dict):
        return []
    library = Path(library_root)
    errors: list[str] = []

    def add(kind: str, asset_id: str, shot_id: str) -> None:
        token = str(asset_id or "").strip()
        if not token:
            return
        meta = _library_meta(library, kind, token)
        errors.extend(validate_asset_for_theme(theme_id, kind, token, meta, shot_id, mode))

    def add_character(char_id: str, shot_id: str, member: dict) -> None:
        add("character", char_id, shot_id)
        for variant in _variant_ids(member, char_id, library):
            add("prop", variant, shot_id)

    for _slot, member in _iter_members(stage_or_spec.get("cast")):
        char_id = member.get("char_id") or member.get("id")
        if isinstance(char_id, str):
            add_character(char_id, "cast", member)

    for prop_key in ("props", "ground_props", "held_props"):
        for _slot, member in _iter_members(stage_or_spec.get(prop_key)):
            prop_id = member.get("prop_id")
            if isinstance(prop_id, str):
                add("prop", prop_id, prop_key)

    for _slot, member in _iter_members(stage_or_spec.get("vehicles")):
        vehicle_id = member.get("vehicle_id") or member.get("id")
        if isinstance(vehicle_id, str):
            add("vehicle", vehicle_id, "vehicles")

    scene_ids = stage_or_spec.get("scenes")
    if isinstance(scene_ids, list):
        for index, item in enumerate(scene_ids):
            if isinstance(item, str):
                add("scene", item, f"scene_{index:02d}")
            elif isinstance(item, dict) and isinstance(item.get("scene_id"), str):
                add("scene", item["scene_id"], str(item.get("id") or f"scene_{index:02d}"))

    shots = []
    for key in ("shots", "beats"):
        block = stage_or_spec.get(key)
        if isinstance(block, list):
            shots.extend(item for item in block if isinstance(item, dict))

    for index, shot in enumerate(shots):
        shot_id = str(shot.get("id") or shot.get("shot_id") or f"shot_{index:02d}")
        scene_id = shot.get("scene_id")
        if isinstance(scene_id, str) and scene_id.strip():
            add("scene", scene_id.strip(), shot_id)
            for prop_id in _ambient_prop_ids(library, scene_id.strip(), shot):
                add("prop", prop_id, shot_id)
        for _slot, actor in _iter_members(shot.get("actors")):
            char_id = actor.get("char_id")
            if isinstance(char_id, str):
                add_character(char_id, shot_id, actor)
        for prop_key in ("props", "ground_props", "held_props"):
            for _slot, prop in _iter_members(shot.get(prop_key)):
                prop_id = prop.get("prop_id")
                if isinstance(prop_id, str):
                    add("prop", prop_id, shot_id)
        for drive_key in ("drive", "drive_fpv"):
            drive = shot.get(drive_key)
            if isinstance(drive, dict) and isinstance(drive.get("vehicle_id"), str):
                add("vehicle", drive["vehicle_id"], shot_id)
        if isinstance(shot.get("vehicle_id"), str):
            add("vehicle", shot["vehicle_id"], shot_id)
        if isinstance(shot.get("fpv_overlay"), str):
            add("prop", shot["fpv_overlay"], shot_id)
        events = shot.get("events")
        if isinstance(events, list):
            for event in events:
                if not isinstance(event, dict):
                    continue
                if isinstance(event.get("prop_id"), str):
                    add("prop", event["prop_id"], shot_id)
                if event.get("op") in {"vehicle_mount", "vehicle_dismount"} and isinstance(event.get("prop"), str):
                    add("vehicle", event["prop"], shot_id)
                elif isinstance(event.get("prop"), str) and event.get("op") in {"prop_give", "prop_take", "prop_place", "prop_state"}:
                    # Slot ids are not asset ids; asset ids live on the prop table.
                    continue
        attacks = shot.get("attacks")
        if isinstance(attacks, list):
            for attack in attacks:
                weapon = attack.get("weapon") if isinstance(attack, dict) else None
                if isinstance(weapon, str) and _is_known_asset(library, "prop", weapon):
                    add("prop", weapon, shot_id)
    return errors


def _is_known_asset(library_root: Path, kind: str, asset_id: str) -> bool:
    token = str(asset_id or "").strip()
    if not token:
        return False
    if token in ERA_BY_ID or _library_meta(library_root, kind, token) is not None:
        return True
    lowered = token.lower()
    return lowered.startswith(("ming_", "qing_", "apoc_", "iso_")) or "matchlock" in lowered
