#!/usr/bin/env python3
"""Cross-shot world state: actors, vehicles, props, and the place they share.

Same-location cuts keep actor placement and injury, and vehicle placement,
doors, and seats. validate_transition reports continuity breaks that a shot
does not justify with an event or an explicit transition_reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spatial_solver import pose_at_frame

POSTURES = ("standing", "crouched", "seated", "dead")
INJURIES = ("healthy", "wounded", "critical", "dead")
DOOR_STATES = ("closed", "open")
ENTER_EVENTS = {"vehicle_enter", "car_enter"}
EXIT_EVENTS = {"vehicle_exit", "car_exit", "vehicle_dismount"}
HANDOFF_EVENTS = {"handoff", "vehicle_handoff"}
SWITCH_EVENTS = EXIT_EVENTS | HANDOFF_EVENTS
HEAL_EVENTS = {"heal", "healed"}
HURT_EVENTS = {"hit", "wound", "damage", "injure"}
DIE_EVENTS = {"die", "kill", "death"}
DOOR_OPEN_EVENTS = {"door_open"}
DOOR_CLOSE_EVENTS = {"door_close"}
VEHICLE_EVENTS = ENTER_EVENTS | EXIT_EVENTS | HANDOFF_EVENTS | DOOR_OPEN_EVENTS | DOOR_CLOSE_EVENTS
PROP_TAKE_EVENTS = {"prop_take", "pickup", "prop_give"}
PROP_DROP_EVENTS = {"prop_drop", "prop_place", "drop"}


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _optional_text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _facing(value: Any, default: int = 1) -> int:
    number = _int(value, default)
    return -1 if number < 0 else 1


def _aid(raw: dict) -> str:
    return _text(raw.get("actor_id") or raw.get("id"))


def _vid(raw: dict) -> str:
    return _text(raw.get("vehicle_id") or raw.get("id"))


def _event_tokens(ev: dict) -> set[str]:
    tokens: set[str] = set()
    for key in ("kind", "op", "step", "type", "state"):
        value = ev.get(key)
        if isinstance(value, str) and value:
            tokens.add(value)
    return tokens


def _event_actor(ev: dict) -> str:
    return _text(ev.get("actor_id") or ev.get("actor") or ev.get("to") or ev.get("target"))


def _has_event(events: list, actor_id: str, tokens: set[str]) -> bool:
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if not (_event_tokens(ev) & tokens):
            continue
        owner = _event_actor(ev)
        if actor_id and owner and owner != actor_id:
            continue
        return True
    return False


def _vehicle_kind(prop_id: str | None, vehicle_id: str | None, seat_id: str | None) -> str:
    if seat_id == "saddle":
        return "moto"
    blob = " ".join(part.lower() for part in (prop_id or "", vehicle_id or "", seat_id or "") if part)
    if any(token in blob for token in ("moto", "motorcycle")):
        return "moto"
    if "suv" in blob or "offroad" in blob:
        return "suv"
    return "other"


def _raw_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        rows = []
        for key, item in value.items():
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("_key", key)
                rows.append(row)
        return rows
    return []


def _pick(data: dict, names: tuple[str, ...]) -> dict:
    return {name: data[name] for name in names if name in data}


@dataclass
class ActorState:
    actor_id: str
    char_id: str
    location_id: str
    x: int
    y: int
    facing: int
    posture: str = "standing"
    injury: str = "healthy"
    held_prop: str | None = None
    vehicle_id: str | None = None
    seat_id: str | None = None
    costume_variant: str = ""

    def to_dict(self) -> dict:
        return {
            "actor_id": self.actor_id,
            "char_id": self.char_id,
            "location_id": self.location_id,
            "x": int(self.x),
            "y": int(self.y),
            "facing": int(self.facing),
            "posture": self.posture,
            "injury": self.injury,
            "held_prop": self.held_prop,
            "vehicle_id": self.vehicle_id,
            "seat_id": self.seat_id,
            "costume_variant": self.costume_variant,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ActorState:
        raw = data or {}
        return cls(
            actor_id=_text(raw.get("actor_id") or raw.get("id")),
            char_id=_text(raw.get("char_id")),
            location_id=_text(raw.get("location_id")),
            x=_int(raw.get("x")),
            y=_int(raw.get("y")),
            facing=_facing(raw.get("facing", 1)),
            posture=_text(raw.get("posture"), "standing"),
            injury=_text(raw.get("injury"), "healthy"),
            held_prop=_optional_text(raw.get("held_prop")),
            vehicle_id=_optional_text(raw.get("vehicle_id")),
            seat_id=_optional_text(raw.get("seat_id")),
            costume_variant=_text(raw.get("costume_variant")),
        )


@dataclass
class VehicleState:
    vehicle_id: str
    prop_id: str
    location_id: str
    x: int
    y: int
    facing: int
    door_state: str = "closed"
    occupants: dict[str, str] = field(default_factory=dict)
    route_id: str | None = None
    s_m: float = 0.0
    speed_mps: float = 0.0
    headlights: bool = False

    def to_dict(self) -> dict:
        return {
            "vehicle_id": self.vehicle_id,
            "prop_id": self.prop_id,
            "location_id": self.location_id,
            "x": int(self.x),
            "y": int(self.y),
            "facing": int(self.facing),
            "door_state": self.door_state,
            "occupants": {str(seat): str(actor) for seat, actor in self.occupants.items()},
            "route_id": self.route_id,
            "s_m": float(self.s_m),
            "speed_mps": float(self.speed_mps),
            "headlights": bool(self.headlights),
        }

    @classmethod
    def from_dict(cls, data: dict) -> VehicleState:
        raw = data or {}
        occupants = raw.get("occupants") if isinstance(raw.get("occupants"), dict) else {}
        return cls(
            vehicle_id=_text(raw.get("vehicle_id") or raw.get("id")),
            prop_id=_text(raw.get("prop_id")),
            location_id=_text(raw.get("location_id")),
            x=_int(raw.get("x")),
            y=_int(raw.get("y")),
            facing=_facing(raw.get("facing", 1)),
            door_state=_text(raw.get("door_state"), "closed"),
            occupants={str(seat): str(actor) for seat, actor in occupants.items()},
            route_id=_optional_text(raw.get("route_id")),
            s_m=_float(raw.get("s_m")),
            speed_mps=_float(raw.get("speed_mps")),
            headlights=bool(raw.get("headlights", False)),
        )


@dataclass
class PropState:
    prop_id: str
    instance_id: str
    owner_actor: str | None = None
    location_id: str = ""
    at: list[int] | None = None
    state: str = "default"

    def to_dict(self) -> dict:
        return {
            "prop_id": self.prop_id,
            "instance_id": self.instance_id,
            "owner_actor": self.owner_actor,
            "location_id": self.location_id,
            "at": list(self.at) if self.at is not None else None,
            "state": self.state,
        }

    @classmethod
    def from_dict(cls, data: dict) -> PropState:
        raw = data or {}
        at = raw.get("at")
        point = None
        if isinstance(at, (list, tuple)) and at:
            point = [_int(at[0]), _int(at[1]) if len(at) > 1 else 0]
        return cls(
            prop_id=_text(raw.get("prop_id")),
            instance_id=_text(raw.get("instance_id") or raw.get("id")),
            owner_actor=_optional_text(raw.get("owner_actor")),
            location_id=_text(raw.get("location_id")),
            at=point,
            state=_text(raw.get("state"), "default"),
        )


@dataclass
class EnvironmentState:
    location_id: str
    time_of_day: str = "day"
    weather: str = "clear"
    weather_intensity: float = 0.0
    destroyed_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "location_id": self.location_id,
            "time_of_day": self.time_of_day,
            "weather": self.weather,
            "weather_intensity": float(self.weather_intensity),
            "destroyed_ids": list(self.destroyed_ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> EnvironmentState:
        raw = data or {}
        destroyed = raw.get("destroyed_ids") if isinstance(raw.get("destroyed_ids"), list) else []
        return cls(
            location_id=_text(raw.get("location_id")),
            time_of_day=_text(raw.get("time_of_day"), "day"),
            weather=_text(raw.get("weather"), "clear"),
            weather_intensity=_float(raw.get("weather_intensity")),
            destroyed_ids=[str(item) for item in destroyed],
        )


def _map_of(value: Any, factory, id_names: tuple[str, ...]) -> dict:
    out: dict = {}
    if value is None:
        return out
    rows: list[tuple[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            rows.append(("", item))
    elif isinstance(value, dict):
        # A single environment object has location_id and no nested state objects.
        if factory is EnvironmentState.from_dict and "location_id" in value and not any(
            isinstance(item, (dict, EnvironmentState)) for item in value.values()
        ):
            rows.append((_text(value.get("location_id")), value))
        else:
            rows.extend(value.items())
    else:
        return out
    for key, item in rows:
        if isinstance(item, dict):
            data = dict(item)
            if not any(data.get(name) for name in id_names):
                data[id_names[0]] = key
            obj = factory(data)
        else:
            obj = item
        obj_id = ""
        for name in id_names:
            obj_id = _text(getattr(obj, name, ""))
            if obj_id:
                break
        obj_id = obj_id or _text(key)
        if obj_id:
            out[obj_id] = obj
    return out


@dataclass
class WorldState:
    actors: dict[str, ActorState] = field(default_factory=dict)
    vehicles: dict[str, VehicleState] = field(default_factory=dict)
    props: dict[str, PropState] = field(default_factory=dict)
    env: dict[str, EnvironmentState] = field(default_factory=dict)
    frame: int = 0

    def __post_init__(self) -> None:
        self.actors = _map_of(self.actors, ActorState.from_dict, ("actor_id",))
        self.vehicles = _map_of(self.vehicles, VehicleState.from_dict, ("vehicle_id",))
        self.props = _map_of(self.props, PropState.from_dict, ("instance_id",))
        if isinstance(self.env, EnvironmentState):
            self.env = {self.env.location_id: self.env}
        else:
            self.env = _map_of(self.env, EnvironmentState.from_dict, ("location_id",))
        self.frame = _int(self.frame)

    def to_dict(self) -> dict:
        return {
            "actors": {key: actor.to_dict() for key, actor in self.actors.items()},
            "vehicles": {key: vehicle.to_dict() for key, vehicle in self.vehicles.items()},
            "props": {key: prop.to_dict() for key, prop in self.props.items()},
            "env": {key: env.to_dict() for key, env in self.env.items()},
            "frame": int(self.frame),
        }

    @classmethod
    def from_dict(cls, data: dict) -> WorldState:
        raw = data or {}
        return cls(
            actors=raw.get("actors") or {},
            vehicles=raw.get("vehicles") or {},
            props=raw.get("props") or {},
            env=raw.get("env") or {},
            frame=_int(raw.get("frame")),
        )

    def copy(self) -> WorldState:
        return WorldState.from_dict(self.to_dict())

    def advance_shot(self, shot_spec: dict | None = None, events: list | None = None) -> WorldState:
        """Return the world after this shot. Same-location cuts keep placement."""
        nxt = self.copy()
        spec = shot_spec or {}
        evs = list(events if events is not None else spec.get("events") or [])
        nxt._mutate_shot(spec, evs)
        return nxt

    def _mutate_shot(self, spec: dict, events: list) -> None:
        location = _text(spec.get("location_id"))
        if "end_frame" in spec:
            self.frame = _int(spec.get("end_frame"), self.frame)
        elif "frame" in spec:
            self.frame = _int(spec.get("frame"), self.frame)

        if location:
            env = self.env.get(location) or EnvironmentState(location_id=location)
            if spec.get("time_of_day"):
                env.time_of_day = _text(spec.get("time_of_day"), env.time_of_day)
            if spec.get("weather"):
                env.weather = _text(spec.get("weather"), env.weather)
            if spec.get("weather_intensity") is not None:
                env.weather_intensity = _float(spec.get("weather_intensity"), env.weather_intensity)
            extra = spec.get("destroyed_ids")
            if isinstance(extra, list):
                for item in extra:
                    token = str(item)
                    if token not in env.destroyed_ids:
                        env.destroyed_ids.append(token)
            self.env[location] = env

        self._overlay_vehicles(spec, location)
        self._overlay_actors(spec, location)
        self._overlay_props(spec, location)
        self._apply_explicit_bindings(spec, events)
        self._apply_events(events)
        self._sync_occupants()
        for actor in self.actors.values():
            if actor.injury == "dead":
                actor.posture = "dead"

    def _overlay_vehicles(self, spec: dict, location: str) -> None:
        for raw in _raw_list(spec.get("vehicles")):
            vid = _vid(raw) or _text(raw.get("_key"))
            if not vid:
                continue
            prev = self.vehicles.get(vid)
            dest = _text(raw.get("location_id") or location or (prev.location_id if prev else ""))
            same = prev is not None and dest == prev.location_id
            if prev is None:
                vehicle = VehicleState.from_dict({**raw, "vehicle_id": vid, "location_id": dest})
            else:
                vehicle = VehicleState.from_dict(prev.to_dict())
                vehicle.location_id = dest
                if raw.get("prop_id"):
                    vehicle.prop_id = _text(raw.get("prop_id"), vehicle.prop_id)
                if "facing" in raw:
                    vehicle.facing = _facing(raw.get("facing"), vehicle.facing)
                if "route_id" in raw:
                    vehicle.route_id = _optional_text(raw.get("route_id"))
                if "s_m" in raw:
                    vehicle.s_m = _float(raw.get("s_m"), vehicle.s_m)
                if "speed_mps" in raw:
                    vehicle.speed_mps = _float(raw.get("speed_mps"), vehicle.speed_mps)
                if "headlights" in raw:
                    vehicle.headlights = bool(raw.get("headlights"))
                if not same:
                    if "x" in raw:
                        vehicle.x = _int(raw.get("x"), vehicle.x)
                    if "y" in raw:
                        vehicle.y = _int(raw.get("y"), vehicle.y)
                    if "door_state" in raw:
                        vehicle.door_state = _text(raw.get("door_state"), vehicle.door_state)
                    if isinstance(raw.get("occupants"), dict):
                        vehicle.occupants = {str(seat): str(actor) for seat, actor in raw["occupants"].items()}
            self.vehicles[vid] = vehicle

    def _overlay_actors(self, spec: dict, location: str) -> None:
        end_frame = _int(spec.get("end_frame"), self.frame)
        for raw in _raw_list(spec.get("actors")):
            aid = _aid(raw) or _text(raw.get("_key"))
            if not aid:
                continue
            prev = self.actors.get(aid)
            dest = _text(raw.get("location_id") or location or (prev.location_id if prev else ""))
            same = prev is not None and dest == prev.location_id
            if prev is None:
                actor = ActorState.from_dict({**raw, "actor_id": aid, "location_id": dest})
            else:
                actor = ActorState.from_dict(prev.to_dict())
                actor.location_id = dest
                if raw.get("char_id"):
                    actor.char_id = _text(raw.get("char_id"), actor.char_id)
                if "costume_variant" in raw:
                    actor.costume_variant = _text(raw.get("costume_variant"))
                if not same:
                    if "x" in raw:
                        actor.x = _int(raw.get("x"), actor.x)
                    if "y" in raw:
                        actor.y = _int(raw.get("y"), actor.y)
                    if "facing" in raw:
                        actor.facing = _facing(raw.get("facing"), actor.facing)
                    if "held_prop" in raw:
                        actor.held_prop = _optional_text(raw.get("held_prop"))
                    if "injury" in raw and prev.injury != "dead":
                        actor.injury = _text(raw.get("injury"), actor.injury)
                    if "posture" in raw and prev.injury != "dead":
                        actor.posture = _text(raw.get("posture"), actor.posture)
                    if "vehicle_id" in raw:
                        actor.vehicle_id = _optional_text(raw.get("vehicle_id"))
                    if "seat_id" in raw:
                        actor.seat_id = _optional_text(raw.get("seat_id"))
                elif prev.injury != "dead" and "posture" in raw and raw.get("posture") != "dead":
                    actor.posture = _text(raw.get("posture"), actor.posture)
            tracks = raw.get("tracks")
            if isinstance(tracks, list) and tracks:
                pose = pose_at_frame(tracks, end_frame)
                if pose is None:
                    last = tracks[-1]
                    if isinstance(last, dict) and last.get("end_frame") is not None:
                        pose = pose_at_frame(tracks, _int(last.get("end_frame")))
                if pose is not None:
                    actor.x = int(round(pose[0]))
                    actor.y = int(round(pose[1]))
                    actor.facing = _facing(pose[3], actor.facing)
            if actor.injury == "dead":
                actor.posture = "dead"
            self.actors[aid] = actor

    def _overlay_props(self, spec: dict, location: str) -> None:
        for raw in _raw_list(spec.get("props")):
            iid = _text(raw.get("instance_id") or raw.get("id") or raw.get("_key"))
            if not iid:
                continue
            prev = self.props.get(iid)
            dest = _text(raw.get("location_id") or location or (prev.location_id if prev else ""))
            if prev is None:
                prop = PropState.from_dict({**raw, "instance_id": iid, "location_id": dest})
            else:
                prop = PropState.from_dict(prev.to_dict())
                prop.location_id = dest
                if raw.get("prop_id"):
                    prop.prop_id = _text(raw.get("prop_id"), prop.prop_id)
                if "state" in raw:
                    prop.state = _text(raw.get("state"), prop.state)
                if "at" in raw and isinstance(raw.get("at"), (list, tuple)):
                    prop.at = [_int(raw["at"][0]), _int(raw["at"][1]) if len(raw["at"]) > 1 else 0]
            self.props[iid] = prop

    def _apply_explicit_bindings(self, spec: dict, events: list) -> None:
        if not (_text(spec.get("transition_reason")).strip() or _has_event(events, "", ENTER_EVENTS | HANDOFF_EVENTS | EXIT_EVENTS)):
            return
        for raw in _raw_list(spec.get("vehicles")):
            vid = _vid(raw) or _text(raw.get("_key"))
            vehicle = self.vehicles.get(vid)
            if vehicle is None or not isinstance(raw.get("occupants"), dict):
                continue
            new_map = {str(seat): str(actor) for seat, actor in raw["occupants"].items()}
            for occ in new_map.values():
                _clear_actor_seat(self.vehicles, occ)
            vehicle.occupants = new_map
            if "door_state" in raw:
                vehicle.door_state = _text(raw.get("door_state"), vehicle.door_state)
        for raw in _raw_list(spec.get("actors")):
            aid = _aid(raw) or _text(raw.get("_key"))
            actor = self.actors.get(aid)
            if actor is None or actor.injury == "dead" or not _edits_allowed(spec, events, aid):
                continue
            if "vehicle_id" in raw:
                actor.vehicle_id = _optional_text(raw.get("vehicle_id"))
            if "seat_id" in raw:
                actor.seat_id = _optional_text(raw.get("seat_id"))
            if actor.vehicle_id and actor.seat_id:
                vehicle = self.vehicles.get(actor.vehicle_id)
                if vehicle is not None:
                    _claim_seat(vehicle, actor.seat_id, aid, self.vehicles)

    def _apply_events(self, events: list) -> None:
        for ev in events:
            if not isinstance(ev, dict):
                continue
            tokens = _event_tokens(ev)
            aid = _event_actor(ev)
            vid = _text(ev.get("vehicle_id") or ev.get("vehicle") or ev.get("to_vehicle"))
            actor = self.actors.get(aid) if aid else None
            if tokens & DIE_EVENTS and actor is not None:
                actor.injury = "dead"
                actor.posture = "dead"
            elif tokens & HURT_EVENTS and actor is not None and actor.injury == "healthy":
                actor.injury = "wounded"
            elif tokens & HEAL_EVENTS and actor is not None and actor.injury != "dead":
                actor.injury = "healthy"
                if actor.posture == "dead":
                    actor.posture = "standing"
            if tokens & HANDOFF_EVENTS and actor is not None:
                seat = _text(ev.get("seat_id") or ev.get("seat") or "saddle")
                target = self.vehicles.get(vid)
                if target is not None and _claim_seat(target, seat, aid, self.vehicles):
                    actor.vehicle_id = vid
                    actor.seat_id = seat
                    actor.posture = "dead" if actor.injury == "dead" else "seated"
                    actor.location_id = target.location_id
            elif tokens & ENTER_EVENTS and actor is not None:
                seat = _text(ev.get("seat_id") or ev.get("seat") or "driver_left")
                target = self.vehicles.get(vid) or _vehicle_by_prop(self.vehicles, _text(ev.get("prop")))
                if target is not None and _claim_seat(target, seat, aid, self.vehicles):
                    actor.vehicle_id = target.vehicle_id
                    actor.seat_id = seat
                    actor.posture = "dead" if actor.injury == "dead" else "seated"
                    actor.location_id = target.location_id
            elif tokens & EXIT_EVENTS and actor is not None:
                _clear_actor_seat(self.vehicles, aid)
                actor.vehicle_id = None
                actor.seat_id = None
                if actor.injury != "dead":
                    actor.posture = "standing"
            vehicle = self.vehicles.get(vid) if vid else None
            if vehicle is None:
                vehicle = _vehicle_by_prop(self.vehicles, _text(ev.get("prop")))
            if vehicle is not None and tokens & DOOR_OPEN_EVENTS:
                vehicle.door_state = "open"
            if vehicle is not None and tokens & DOOR_CLOSE_EVENTS:
                vehicle.door_state = "closed"
            if vehicle is not None and "headlights_on" in tokens:
                vehicle.headlights = True
            if tokens & PROP_DROP_EVENTS and actor is not None:
                dropped = _optional_text(ev.get("instance_id") or ev.get("prop") or actor.held_prop)
                if dropped and actor.held_prop == dropped:
                    actor.held_prop = None
                prop = self.props.get(dropped or "")
                if prop is not None and prop.owner_actor == aid:
                    prop.owner_actor = None
            elif tokens & PROP_TAKE_EVENTS and actor is not None:
                taken = _optional_text(ev.get("instance_id") or ev.get("prop") or ev.get("held_prop"))
                if taken and not _other_holder(self.actors, taken, aid):
                    for other in self.actors.values():
                        if other.actor_id != aid and other.held_prop == taken:
                            other.held_prop = None
                    actor.held_prop = taken
                    prop = self.props.get(taken)
                    if prop is not None:
                        prop.owner_actor = aid
            destroyed = ev.get("destroyed_id") or ev.get("target_id")
            if "destroy" in tokens and destroyed:
                loc = _text(ev.get("location_id") or (actor.location_id if actor else ""))
                if loc:
                    env = self.env.get(loc) or EnvironmentState(location_id=loc)
                    if str(destroyed) not in env.destroyed_ids:
                        env.destroyed_ids.append(str(destroyed))
                    self.env[loc] = env

    def _sync_occupants(self) -> None:
        assigned: dict[str, tuple[str, str]] = {}
        for vid, vehicle in self.vehicles.items():
            for seat, aid in list(vehicle.occupants.items()):
                if not aid:
                    vehicle.occupants.pop(seat, None)
                    continue
                if aid in assigned:
                    vehicle.occupants.pop(seat, None)
                    continue
                assigned[aid] = (vid, seat)
        for aid, actor in self.actors.items():
            if aid in assigned:
                vid, seat = assigned[aid]
                actor.vehicle_id = vid
                actor.seat_id = seat
                vehicle = self.vehicles.get(vid)
                if vehicle is not None:
                    actor.location_id = vehicle.location_id
                if actor.injury != "dead":
                    actor.posture = "seated"
            elif actor.vehicle_id or actor.seat_id:
                actor.vehicle_id = None
                actor.seat_id = None
                if actor.injury != "dead" and actor.posture == "seated":
                    actor.posture = "standing"

    def actor_vehicle_kind(self, actor: ActorState) -> str:
        vehicle = self.vehicles.get(actor.vehicle_id or "")
        prop_id = vehicle.prop_id if vehicle is not None else ""
        return _vehicle_kind(prop_id, actor.vehicle_id, actor.seat_id)


def _edits_allowed(spec: dict, events: list, actor_id: str) -> bool:
    if _text(spec.get("transition_reason")).strip():
        return True
    return _has_event(events, actor_id, VEHICLE_EVENTS)


def _clear_actor_seat(vehicles: dict[str, VehicleState], actor_id: str) -> None:
    for vehicle in vehicles.values():
        for seat, occ in list(vehicle.occupants.items()):
            if occ == actor_id:
                vehicle.occupants.pop(seat, None)


def _claim_seat(vehicle: VehicleState, seat: str, actor_id: str, vehicles: dict[str, VehicleState]) -> bool:
    current = vehicle.occupants.get(seat)
    if current and current != actor_id:
        return False
    _clear_actor_seat(vehicles, actor_id)
    vehicle.occupants[seat] = actor_id
    return True


def _vehicle_by_prop(vehicles: dict[str, VehicleState], prop_id: str) -> VehicleState | None:
    if not prop_id:
        return None
    for vehicle in vehicles.values():
        if vehicle.prop_id == prop_id or vehicle.vehicle_id == prop_id:
            return vehicle
    return None


def _other_holder(actors: dict[str, ActorState], instance_id: str, actor_id: str) -> str | None:
    for actor in actors.values():
        if actor.actor_id != actor_id and actor.held_prop == instance_id:
            return actor.actor_id
    return None


def _spec_vehicle_prop(spec: dict, prev: WorldState, vehicle_id: str | None) -> str:
    if not vehicle_id:
        return ""
    for raw in _raw_list(spec.get("vehicles")):
        if (_vid(raw) or _text(raw.get("_key"))) == vehicle_id:
            return _text(raw.get("prop_id"))
    vehicle = prev.vehicles.get(vehicle_id)
    return vehicle.prop_id if vehicle is not None else ""


def _shot_vehicle_id(spec: dict, state: WorldState) -> str:
    if spec.get("vehicle_id"):
        return _text(spec.get("vehicle_id"))
    drive = spec.get("drive_fpv")
    if isinstance(drive, dict) and drive.get("vehicle_id"):
        return _text(drive.get("vehicle_id"))
    rows = _raw_list(spec.get("vehicles"))
    if rows:
        return _vid(rows[0]) or _text(rows[0].get("_key"))
    for vehicle in state.vehicles.values():
        if "driver_left" in vehicle.occupants:
            return vehicle.vehicle_id
    return ""


def _driver(state: WorldState, vehicle_id: str, spec: dict) -> ActorState | None:
    named = _text(spec.get("driver_id") or spec.get("driver"))
    if named and named in state.actors:
        return state.actors[named]
    if vehicle_id and vehicle_id in state.vehicles:
        aid = state.vehicles[vehicle_id].occupants.get("driver_left")
        if aid and aid in state.actors:
            return state.actors[aid]
    for actor in state.actors.values():
        if actor.seat_id == "driver_left" and (not vehicle_id or actor.vehicle_id == vehicle_id):
            return actor
    return None


def _duplicate_messages(state: WorldState) -> list[str]:
    issues: list[str] = []
    holders: dict[str, str] = {}
    for actor in state.actors.values():
        if not actor.held_prop:
            continue
        previous = holders.get(actor.held_prop)
        if previous and previous != actor.actor_id:
            issues.append(f"prop {actor.held_prop} held by {previous} and {actor.actor_id}")
        else:
            holders[actor.held_prop] = actor.actor_id
    for prop in state.props.values():
        if not prop.owner_actor or not prop.instance_id:
            continue
        holder = holders.get(prop.instance_id)
        if holder and holder != prop.owner_actor:
            issues.append(f"prop {prop.instance_id} held by {holder} and {prop.owner_actor}")
    seats: dict[tuple[str, str], str] = {}
    for actor in state.actors.values():
        if not actor.vehicle_id or not actor.seat_id:
            continue
        key = (actor.vehicle_id, actor.seat_id)
        previous = seats.get(key)
        if previous and previous != actor.actor_id:
            issues.append(
                f"seat {actor.seat_id} on {actor.vehicle_id} claimed by {previous} and {actor.actor_id}"
            )
        else:
            seats[key] = actor.actor_id
    for vehicle in state.vehicles.values():
        seen: dict[str, str] = {}
        for seat, aid in vehicle.occupants.items():
            if aid in seen:
                issues.append(f"actor {aid} occupies both {seen[aid]} and {seat} on {vehicle.vehicle_id}")
            else:
                seen[aid] = seat
            key = (vehicle.vehicle_id, seat)
            previous = seats.get(key)
            if previous and previous != aid:
                issues.append(f"seat {seat} on {vehicle.vehicle_id} claimed by {previous} and {aid}")
    return issues


def _explicit_issues(prev: WorldState, spec: dict, events: list) -> list[str]:
    issues: list[str] = []
    location = _text(spec.get("location_id"))
    holders: dict[str, str] = {}
    seats: dict[tuple[str, str], str] = {}
    for raw in _raw_list(spec.get("actors")):
        aid = _aid(raw) or _text(raw.get("_key"))
        if not aid:
            continue
        held = _optional_text(raw.get("held_prop")) if "held_prop" in raw else None
        if held:
            previous = holders.get(held)
            if previous and previous != aid:
                issues.append(f"prop {held} held by {previous} and {aid}")
            else:
                holders[held] = aid
        vid = _optional_text(raw.get("vehicle_id")) if "vehicle_id" in raw else None
        seat = _optional_text(raw.get("seat_id")) if "seat_id" in raw else None
        if vid and seat:
            key = (vid, seat)
            previous = seats.get(key)
            if previous and previous != aid:
                issues.append(f"seat {seat} on {vid} claimed by {previous} and {aid}")
            else:
                seats[key] = aid
        prev_actor = prev.actors.get(aid)
        if prev_actor is None:
            continue
        dest = _text(raw.get("location_id") or location or prev_actor.location_id)
        same = dest == prev_actor.location_id
        if same and (prev_actor.injury == "dead" or prev_actor.posture == "dead"):
            if "injury" in raw and raw.get("injury") != "dead":
                issues.append(f"dead actor {aid} must stay dead at {prev_actor.location_id}")
            if "posture" in raw and raw.get("posture") != "dead":
                issues.append(f"dead actor {aid} must stay dead at {prev_actor.location_id}")
        if same and prev_actor.injury == "wounded" and raw.get("injury") == "healthy":
            if not _has_event(events, aid, HEAL_EVENTS):
                issues.append(f"wounded actor {aid} must keep injury wounded unless healed")
        if ("vehicle_id" in raw or "seat_id" in raw) and prev_actor.vehicle_id:
            next_vid = _text(raw.get("vehicle_id") or prev_actor.vehicle_id)
            next_seat = _text(raw.get("seat_id") or prev_actor.seat_id)
            prev_kind = prev.actor_vehicle_kind(prev_actor)
            next_kind = _vehicle_kind(_spec_vehicle_prop(spec, prev, next_vid), next_vid, next_seat)
            if prev_kind == "suv" and next_kind == "moto" and not _switch_justified(spec, events, aid):
                issues.append(f"{aid} switches from SUV to motorcycle without a vehicle_exit or handoff event")
    for raw in _raw_list(spec.get("vehicles")):
        vid = _vid(raw) or _text(raw.get("_key"))
        occupants = raw.get("occupants") if isinstance(raw.get("occupants"), dict) else {}
        seen: dict[str, str] = {}
        for seat, aid in occupants.items():
            aid = _text(aid)
            if aid in seen:
                issues.append(f"actor {aid} occupies both {seen[aid]} and {seat} on {vid}")
            else:
                seen[aid] = str(seat)
            key = (vid, str(seat))
            previous = seats.get(key)
            if previous and previous != aid:
                issues.append(f"seat {seat} on {vid} claimed by {previous} and {aid}")
            else:
                seats[key] = aid
    for raw in _raw_list(spec.get("props")):
        iid = _text(raw.get("instance_id") or raw.get("id") or raw.get("_key"))
        owner = _optional_text(raw.get("owner_actor"))
        if iid and owner:
            holder = holders.get(iid)
            if holder and holder != owner:
                issues.append(f"prop {iid} held by {holder} and {owner}")
    return issues


def _switch_justified(spec: dict, events: list, actor_id: str) -> bool:
    if _has_event(events, actor_id, SWITCH_EVENTS):
        return True
    reason = _text(spec.get("transition_reason"))
    return reason in SWITCH_EVENTS


def _continuity_issues(prev: WorldState, nxt: WorldState, spec: dict, events: list) -> list[str]:
    issues = _duplicate_messages(nxt)
    location = _text(spec.get("location_id"))
    for aid, prev_actor in prev.actors.items():
        actor = nxt.actors.get(aid)
        if actor is None:
            continue
        same = actor.location_id == prev_actor.location_id or (location and location == prev_actor.location_id)
        if prev_actor.injury == "dead" and actor.injury != "dead" and same:
            issues.append(f"dead actor {aid} must stay dead at {prev_actor.location_id}")
        if prev_actor.injury == "wounded" and actor.injury == "healthy" and same:
            if not _has_event(events, aid, HEAL_EVENTS):
                issues.append(f"wounded actor {aid} must keep injury wounded unless healed")
        prev_kind = prev.actor_vehicle_kind(prev_actor)
        next_kind = nxt.actor_vehicle_kind(actor)
        if prev_kind == "suv" and next_kind == "moto" and not _switch_justified(spec, events, aid):
            issues.append(f"{aid} switches from SUV to motorcycle without a vehicle_exit or handoff event")

    shot_type = _text(spec.get("shot_type") or spec.get("type"))
    mode = _text(spec.get("mode") or spec.get("output_mode") or "production")
    if shot_type == "fpv_drive" and mode == "production":
        vid = _shot_vehicle_id(spec, nxt)
        driver = _driver(nxt, vid, spec)
        reason = _text(spec.get("transition_reason")).strip()
        if driver is None or driver.seat_id != "driver_left":
            issues.append("fpv_drive production requires the driver seated in driver_left")
        else:
            prev_driver = prev.actors.get(driver.actor_id)
            already = (
                prev_driver is not None
                and prev_driver.seat_id == "driver_left"
                and bool(prev_driver.vehicle_id)
                and (not vid or prev_driver.vehicle_id == vid)
            )
            entered = _has_event(events, driver.actor_id, ENTER_EVENTS)
            if not (already or entered or reason):
                issues.append(
                    "fpv_drive production requires vehicle_enter/car_enter or an explicit transition_reason"
                )
    return issues


def validate_transition(prev_state: WorldState, next_shot_spec: dict | None, events: list | None = None) -> list[str]:
    """Return continuity and occupancy violations for the cut into next_shot_spec."""
    spec = next_shot_spec or {}
    evs = list(events if events is not None else spec.get("events") or [])
    issues = _explicit_issues(prev_state, spec, evs)
    projected = prev_state.advance_shot(spec, evs)
    issues.extend(_continuity_issues(prev_state, projected, spec, evs))
    unique: list[str] = []
    seen: set[str] = set()
    for issue in issues:
        if issue not in seen:
            seen.add(issue)
            unique.append(issue)
    return unique

