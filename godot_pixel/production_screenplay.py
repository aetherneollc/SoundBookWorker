"""Preflight for generated episodes, before asset generation and before stage compilation."""

import functools
import json
import re
from pathlib import Path

from asset_era_gate import PRODUCTION_PROFILES, validate_stage_assets

CARRY_BEATS = {"walk", "say", "leave", "look", "watch", "listen", "wait", "stand", "turn"}
ACTIVITIES = {"look", "watch", "listen", "search", "pickup", "take", "use", "work", "refuel", "fix",
              "kneel", "draw", "draw_gun", "draw_blade", "holster", "aim", "cover", "duck", "guard",
              "ready", "stand", "rise", "lower", "turn", "reel", "wait", "hold"}
CARRY_ACTIONS = {"idle", "walk", "run", "talk", "look_around", "pickup_low"}
FERRY_DEPARTURE = re.compile(
    r"船[^，。！？,.!?]{0,8}(?:离岸|驶离|开走)|\b(?:boat|ferry)\b[^,.!?]{0,18}(?:left the (?:dock|shore)|sailed away)",
    re.I,
)
DEPARTURE_PENDING = re.compile(r"还没|没有|未|等|若|准备|将|快要|要离岸|要开船|will |would |not |waiting|about to", re.I)


def production_play(play: dict, library: Path, *, packed: bool = False) -> dict:
    """Apply the canonical theme profile even to manifests made before it was exported."""
    theme = play.get("theme")
    policy = PRODUCTION_PROFILES.get(theme)
    if not policy:
        return play

    @functools.lru_cache
    def metadata(section: str, asset: str, filename: str) -> dict:
        path = library / section / asset / filename
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    cast = play.get("cast", {})
    for who, role in cast.items():
        char = role.get("char")
        vehicle = role.get("vehicle")
        if char in policy["retired"] or (vehicle and vehicle not in policy["exterior_vehicles"]):
            raise ValueError(f"cast {who}: retired character or unapproved vehicle {char}/{vehicle or ''}")

    play = {**play, "asset_profile": policy["asset_profile"]}
    if packed:
        assets = {"asset_profile": play["asset_profile"],
                  "cast": {who: {**role, "char_id": role["char"]} for who, role in cast.items()}}
        issues = validate_stage_assets(assets, theme, library)
        if issues:
            raise ValueError("; ".join(issues))
        for who, role in cast.items():
            char = role["char"]
            meta = metadata("characters", char, "character.json")
            locomotion = meta.get("actions", {}).get("walk", {})
            if meta.get("style_tier") != "traced_v1" or locomotion.get("frames", 0) < 4 or not locomotion.get("stride_px"):
                raise ValueError(f"cast {who}: {char} has no approved traced walking cycle")

    def supports(who: str, asset: str) -> bool:
        char = cast.get(who, {}).get("char", "")
        meta = metadata("characters", char, "character.json")
        actions = meta.get("carry_actions", {}).get(asset, [])
        return (bool(asset) and not meta.get("always_holds") and CARRY_ACTIONS.issubset(actions)
                and (library / "characters" / char / "variants" / f"{asset}.png").is_file()
                and bool(metadata("props", asset, "prop.json").get("holdable")))

    sequences = play.get("sequences", [])
    vehicle_cargo: dict[str, tuple[str, str]] = {}
    active: set[str] = set()
    for scene, sequence in enumerate(sequences, 1):
        prefix = f"sequence {scene}"
        if sequence.get("type") == "drive":
            raise ValueError(f"{prefix}: legacy driving views are disabled in generated episodes")
        props: dict[str, str] = {}
        held: dict[str, str] = {}
        moving_props: set[str] = set()
        needs_ferry_motion = False
        parked_by = None
        for index, beat in enumerate(sequence.get("beats", []), 1):
            verb = beat.get("act") if beat.get("do") == "act" else beat.get("do")
            who, slot = beat.get("who"), beat.get("thing")
            at = f"{prefix}, beat {index} ({verb})"
            lines = beat.get("text") or []
            if isinstance(lines, str):
                lines = [lines]
            needs_ferry_motion |= any(FERRY_DEPARTURE.search(line) and not DEPARTURE_PENDING.search(line)
                                      for line in lines if isinstance(line, str))
            meanwhile = beat.get("meanwhile") or {}
            if verb not in {"present", "place", "enter"}:
                active.update(role for role in [who, beat.get("with"), *meanwhile] if role in cast)
            if verb == "place":
                asset = beat.get("asset")
                if asset in policy["retired"]:
                    raise ValueError(f"{at}: retired prop {asset}")
                if slot in props:
                    raise ValueError(f"{at}: prop slot {slot} is already in use")
                props[slot] = asset
            if "put_down" in beat:
                if verb not in ACTIVITIES or who not in held or held[who] != beat["put_down"] or slot == held[who]:
                    raise ValueError(f"{at}: put_down needs a separate prop currently carried by {who}")
                del held[who]
            if slot in held.values():
                raise ValueError(f"{at}: set down {slot} before interacting with it")
            wrong_followup = "then" in beat and beat["then"] not in CARRY_BEATS
            if who in held and (verb not in CARRY_BEATS or wrong_followup):
                raise ValueError(f"{at}: {who} must set down {held[who]} first")
            targets = [beat.get("at"), beat.get("with"), *(beat.get("kills") or [])]
            if verb in {"shoot", "strike", "duel"} and any(target in held for target in targets):
                raise ValueError(f"{at}: a combat target is still carrying a two-handed prop")
            if any(role in held and action not in CARRY_BEATS for role, action in meanwhile.items()):
                raise ValueError(f"{at}: a simultaneous action requires free hands")
            if "carry" in beat:
                asset = props.get(slot, "")
                if (beat["carry"] is not True or verb not in {"pickup", "take"} or beat.get("armed")
                        or wrong_followup or not supports(who, asset)):
                    raise ValueError(f"{at}: no approved two-handed carry animation for {who}/{asset or slot}")
                held[who] = slot
            if verb == "arrive" or (verb == "present" and beat.get("parked")):
                if parked_by or not cast.get(who, {}).get("vehicle"):
                    raise ValueError(f"{at}: requires an approved vehicle and a free parking spot")
                parked_by = who
            if "unload" in beat:
                item = beat["unload"]
                loaded = vehicle_cargo.get(who)
                if (verb != "arrive" or not isinstance(item, dict) or not loaded
                        or loaded != (item.get("thing"), item.get("asset")) or loaded[0] in props
                        or not supports(who, loaded[1])):
                    raise ValueError(f"{at}: unload must match what the same driver loaded earlier")
                del vehicle_cargo[who]
                props[loaded[0]] = loaded[1]
                held[who] = loaded[0]
            if verb == "leave":
                if not parked_by or parked_by != who:
                    raise ValueError(f"{at}: only the driver can take the parked vehicle")
                if who in held:
                    if who in vehicle_cargo:
                        raise ValueError(f"{at}: the driver already has cargo waiting to unload")
                    carried = held.pop(who)
                    vehicle_cargo[who] = (carried, props.pop(carried))
                parked_by = None
            if verb == "move_prop":
                moving_props.add(slot)
        if needs_ferry_motion and not any(props.get(slot) == "ming_ferry_departing" for slot in moving_props):
            raise ValueError(f"{prefix}: ferry departure in narration needs a visible move_prop beat")
        if scene < len(sequences) and held:
            raise ValueError(f"{prefix}: put down carried props or take them to a vehicle before cutting away")
    if theme == "ming" and len(sequences) >= 3 and len(cast) >= 3 and len(active) < 3:
        raise ValueError("Ming episode: at least three of the available characters must participate in the story")
    return play
