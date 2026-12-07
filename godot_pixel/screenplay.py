#!/usr/bin/env python3
"""The director: a screenplay in, a finished pixel film out.

    python screenplay.py screenplays/<name>.json [--out DIR] [--voice moss|edge|none] [--no-render] [--only A-B]

A screenplay says who is in the story, where each sequence plays, and beat by beat what happens
and what is said over it (docs/PIXEL_SCREENPLAY.md). It never gives a pixel position, a frame count, a
camera or a sound. Those are decided here, the same way for every story:

  staging   where people stand comes from the place (landmarks, the parked car) and from each
            other (gun range, blade range, cover behind the car); positions carry over from beat
            to beat, so nobody jumps.
  timing    every action lasts as long as its animation, read from the character's own sheet;
            every shot lasts as long as its action and the line spoken over it.
  framing   a wide shot shows where everyone is, a pan follows a long walk, a tight shot is used
            when two people are close enough to share it, and a volley of shots opens on the
            shooter before it cuts to the whole street.
  light     headlamps are on only where the place is dark; a map shown at night is graded dark.
  fights    a shot, a cut or a blow is built around the frame on which it lands: the flash, the
            sparks, the sound and the other person's reaction all hang on that frame.
  sound     every landed frame gets its sound; the loud moments get a low boom under them.

The result goes through the same compiler, player and encoder as every other pixel film.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import voice_lines
from make_stage7_3min_films import _attach_drives, audio_report
from qc.auto_qc import audit_rendered_video
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import render, validate_stage_v2
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
OUT = ROOT / "output" / "screenplays"
FPS = 24
VIEW_W = 320                # the camera sees 320 scene pixels at zoom 1, 160 at zoom 2
CAMERA_Y = 140
HELD = 100000               # an anim_offset past any one-shot action: the track shows its last frame
LEAD, TAIL = 6, 12          # frames of picture before a line starts and after it ends
GUN_RANGE = 170             # how far apart two people with guns stand
BLADE_RANGE = 96            # how far apart two people with blades stand before they close
BLADE_REACH = 34            # feet to feet as a blade is swung (the combat check allows 24 to 42 as it lands)
COVER_BEHIND_CAR = 106      # from the middle of the car to the spot behind its tail
SOFT_ACTIONS = {"talk", "look_around", "alert_idle", "use", "pickup_low", "kneel_down"}
SHOT_MAX = 192              # the compiler's limit for the calm shot types


class ScreenplayError(ValueError):
    """The screenplay asks for something that cannot be staged."""


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the cast

class Role:
    """One member of the cast and what that character's sprite sheet can do."""

    def __init__(self, role_id: str, entry: dict) -> None:
        self.id = role_id
        self.char_id = entry["char"]
        folder = LIBRARY / "characters" / self.char_id
        if not (folder / "character.json").is_file():
            raise ScreenplayError(f"cast {role_id!r}: no character {self.char_id!r} in the library")
        self.doc = _read(folder / "character.json")
        self.actions = self.doc["actions"]
        self.foot = self.doc.get("foot", [32, 92])
        weapons = entry.get("weapons") or ([entry["weapon"]] if entry.get("weapon") else [])
        self.weapons = [str(weapon) for weapon in weapons]
        self.voice = entry.get("voice")
        self.vehicle = entry.get("vehicle")
        self.name = entry.get("name", role_id)
        # A character drawn with a weapon in every frame is never unarmed, whatever the screenplay says.
        self.always_holds = self.doc.get("always_holds")
        if self.always_holds and self.always_holds not in self.weapons:
            self.weapons.insert(0, self.always_holds)

    @staticmethod
    def is_gun(weapon: str | None) -> bool:
        return bool(weapon) and any(word in weapon for word in ("rifle", "gun", "pistol", "musket"))

    def weapon_of(self, kind: str) -> str | None:
        """The role's gun, or its blade."""
        for weapon in self.weapons:
            if self.is_gun(weapon) == (kind == "gun"):
                return weapon
        return None

    def has(self, action: str) -> bool:
        return action in self.actions

    def shown_armed(self, action: str, holding: str | None) -> bool:
        """Whether this action is drawn with that weapon in hand."""
        drawn = (self.doc.get("variant_actions") or {}).get(holding or "")
        return drawn is None or action in drawn

    def stance(self, holding: str | None) -> str:
        """The ready pose: gun levelled, blade on guard, or simply standing."""
        if holding and self.is_gun(holding) and self.has("aim_rifle"):
            return "aim_rifle"
        if holding and not self.is_gun(holding) and self.has("aim"):
            return "aim"
        return "idle"

    def act(self, action: str, holding: str | None) -> str:
        """The action to really play: the one asked for when the sheet has it and it does not make
        the weapon in his hand vanish, otherwise the nearest pose that is safe."""
        if self.has(action) and not (holding and action in SOFT_ACTIONS and not self.shown_armed(action, holding)):
            return action
        if action == "crouch_cover":
            return self.stance(holding)
        if holding and action in SOFT_ACTIONS | {"alert_idle"}:
            return "idle" if self.shown_armed("idle", holding) else self.stance(holding)
        return "idle"

    def length(self, action: str) -> int:
        """Film frames one play of the action takes."""
        spec = self.actions[action]
        return max(1, round(spec["frames"] * FPS / float(spec["fps"])))

    def landing(self, action: str, default: float) -> int:
        """Film frames from the start of an action to the frame on which it lands."""
        spec = self.actions[action]
        if "contact" in spec:
            return round(spec["contact"] * FPS / float(spec["fps"]))
        return round(self.length(action) * default)

    def speed(self, action: str, holding: str | None) -> float:
        """Scene pixels per film frame the sprite's feet cover, so they do not slide."""
        spec = self.actions[action]
        stride = (spec.get("variant_stride_px") or {}).get(holding or "", spec.get("stride_px", 2.0))
        return float(stride) * float(spec["fps"]) / FPS

    def end_shift(self, action: str) -> int:
        return int(self.actions[action].get("end_shift_px", 0))

    def muzzle(self, action: str) -> tuple[int, int]:
        """Muzzle of a levelled gun as (forward, up) from the feet."""
        spec = self.actions.get(action, {})
        points = (spec.get("directions", {}).get("side", {}) or {}).get("muzzle")
        if points:
            x, y = points[min(len(points) - 1, int(spec.get("contact", 0)))]
            return int(x) - int(self.foot[0]), int(self.foot[1]) - int(y)
        return 30, 46


# ---------------------------------------------------------------- one actor in one shot

class Timeline:
    """An actor's tracks for a shot, built step by step; each step starts where the last ended."""

    def __init__(self, role: Role, x: float, y: int, facing: int, holding: str | None) -> None:
        self.role, self.x, self.y, self.facing, self.holding = role, float(x), y, facing, holding
        self.cursor = 0
        self.tracks: list[dict] = []

    def _add(self, action: str, frames: int, to_x: float | None = None, **extra) -> None:
        if frames <= 0:
            return
        end_x = self.x if to_x is None else float(to_x)
        self.tracks.append({"start_frame": self.cursor, "end_frame": self.cursor + frames, "action": action,
                            "dir": "side", "facing": self.facing,
                            "from": [round(self.x), self.y], "to": [round(end_x), self.y], **extra})
        self.cursor += frames
        self.x = end_x

    def hold(self, action: str, frames: int, **extra) -> "Timeline":
        self._add(self.role.act(action, self.holding), frames, **extra)
        return self

    def until(self, frame: int, action: str, **extra) -> "Timeline":
        return self.hold(action, frame - self.cursor, **extra)

    def play(self, action: str, fallback_frames: int = 0) -> "Timeline":
        """A one-shot action for exactly as long as its animation. An action that ends a step away
        from where it began (a stagger, a lunge) carries the actor there: its sprite sheet is
        drawn for a track that covers that step evenly."""
        if not self.role.has(action):
            return self.hold("idle", fallback_frames)
        self._add(action, self.role.length(action), to_x=self.x + self.facing * self.role.end_shift(action))
        return self

    def turn(self, facing: int) -> "Timeline":
        self.facing = facing
        return self

    def go(self, x: float, pace: str = "walk") -> "Timeline":
        """Walk or run to x at the speed the sprites were drawn for."""
        distance = abs(x - self.x)
        if distance < 2:
            return self
        action = pace if self.role.has(pace) else "walk"
        other = "run" if action == "walk" else "walk"
        if self.holding and not self.role.shown_armed(action, self.holding) and self.role.has(other) \
                and self.role.shown_armed(other, self.holding):
            action = other       # the gait that is drawn with the weapon in hand
        self.facing = 1 if x > self.x else -1
        # The feet must cover the ground the sprites were drawn for. A long way is exact to within a
        # frame; a few steps are taken at whichever gait fits them; a hand's breadth is a shuffle.
        gaits = [action] + (["walk"] if action != "walk" and self.role.has("walk")
                            and (not self.holding or self.role.shown_armed("walk", self.holding)) else [])
        for gait in gaits:
            speed = self.role.speed(gait, self.holding)
            frames = max(3, round(distance / speed))
            if abs(distance - frames * speed) <= 0.2 * frames * speed:
                self._add(gait, frames, to_x=x)
                return self
        self._add(self.role.act("idle", self.holding), 4, to_x=x)
        return self


# ---------------------------------------------------------------- a place and who is in it

class Place:
    def __init__(self, scene_id: str) -> None:
        path = LIBRARY / "scenes" / scene_id / "scene.json"
        if not path.is_file():
            raise ScreenplayError(f"no scene {scene_id!r} in the library")
        doc = _read(path)
        self.scene_id = scene_id
        self.width = int(doc.get("size", [640, 320])[0])
        self.ground = int((doc.get("lanes") or {}).get("near", 296))
        self.walk = tuple(doc.get("walk_x") or (24, self.width - 24))
        self.landmarks = {mark["id"]: int(mark["x"]) for mark in doc.get("landmarks") or []}
        self.time = str(doc.get("time_of_day") or ("night" if "night" in scene_id else "day"))
        self.spots: dict[str, dict] = {}       # role id -> x, facing, holding, pose
        self.car: dict | None = None           # owner, asset, x
        self.things: dict[str, dict] = {}      # slot id -> asset, x, state
        self.fought = False

    @property
    def dark(self) -> bool:
        return self.time == "night"

    def clamp(self, x: float) -> int:
        return int(max(self.walk[0], min(self.walk[1], round(x))))

    def camera_x(self, *points: float, view: int = VIEW_W) -> int:
        """Left edge of a view that centres the points."""
        middle = (min(points) + max(points)) / 2.0
        return int(max(0, min(self.width - view, round(middle - view / 2))))


class Shot:
    """One shot being staged: frames are counted from its own start."""

    def __init__(self, kind: str, mood: str, place: Place | None = None) -> None:
        self.kind, self.mood, self.place = kind, mood, place      # kind: calm, fight, closeup, vista, drive
        self.actors: dict[str, Timeline] = {}
        self.poses: dict[str, str] = {}
        self.props: list[dict] = []
        self.events: list[dict] = []
        self.sfx: list[dict] = []
        self.camera: tuple | None = None
        self.lines: list[dict] = []
        self.least = 0
        self.cut: int | None = None      # end the shot exactly here, whatever is still going on
        self.extra: dict = {}
        self.frames = 0

    def effect(self, at: int, kind: str, frames: int, **more) -> None:
        self.events.append({"offset": max(0, at), "op": "effect", "kind": kind, "frames": frames, **more})

    def sound(self, at: int, file: str, volume: float = 0.85, until: int | None = None) -> None:
        entry = {"file": file, "offset": max(0, at), "volume": volume}
        if until is not None:
            entry.update(loop=True, end_offset=until)
        self.sfx.append(entry)

    def busy_until(self) -> int:
        ends = [timeline.cursor for timeline in self.actors.values()]
        ends += [event["offset"] + int(event.get("frames", 0)) for event in self.events]
        return max(ends + [self.least])


# ---------------------------------------------------------------- the director

class Director:
    def __init__(self, play: dict) -> None:
        self.play = play
        self.cast = {role_id: Role(role_id, entry) for role_id, entry in (play.get("cast") or {}).items()}
        self.place: Place | None = None
        self.shots: list[Shot] = []
        self.vistas = 0
        self.spoken: dict[int, list[dict]] = {}     # id(beat) -> its lines, voiced before staging

    # ---- words

    def collect_lines(self) -> list[dict]:
        """Every narration and dialogue line of the screenplay, in order, as records the voice
        module fills in with a length (and a file). Staging reads them back beat by beat."""
        every = []
        narrator = self.play.get("narrator_voice")
        for sequence in self.play["sequences"]:
            for beat in ([sequence] if sequence.get("type") == "vista" else sequence.get("beats", [])):
                found = []
                texts = beat.get("text")
                for text in ([texts] if isinstance(texts, str) else list(texts or [])):
                    found.append({"text": text, "kind": "narration", "voice": narrator})
                if beat.get("line"):
                    speaker = self.cast.get(str(beat.get("who")))
                    found.append({"text": beat["line"], "kind": "dialogue",
                                  "speaker": speaker.name if speaker else "",
                                  "voice": (speaker.voice if speaker else None) or narrator})
                for line in found:
                    if not line["voice"]:
                        del line["voice"]
                self.spoken[id(beat)] = found
                every += found
        return every

    def _lines_of(self, beat: dict) -> list[dict]:
        return self.spoken.get(id(beat), [])

    @staticmethod
    def _need(lines: list[dict]) -> int:
        """Frames a shot must last for its lines to be heard."""
        if not lines:
            return 0
        return LEAD + sum(round(line["seconds"] * FPS) + 8 for line in lines) - 8 + TAIL

    # ---- shots

    def _role(self, beat: dict, key: str = "who") -> Role:
        name = beat.get(key)
        if name not in self.cast:
            raise ScreenplayError(f"beat {beat!r}: {key} must name a member of the cast")
        return self.cast[name]

    def _spot(self, role: Role) -> dict:
        if role.id not in self.place.spots:
            raise ScreenplayError(f"{role.id!r} is not in {self.place.scene_id} yet: bring them in with 'enter' or 'arrive'")
        return self.place.spots[role.id]

    def _open(self, kind: str, mood: str) -> Shot:
        """A new shot in the current place with everyone present where the last shot left them."""
        shot = Shot(kind, mood, self.place)
        for role_id, spot in self.place.spots.items():
            shot.actors[role_id] = Timeline(self.cast[role_id], spot["x"], self.place.ground, spot["facing"],
                                            spot["holding"])
            shot.poses[role_id] = spot["pose"]
        return shot

    def _rest(self, role: Role, pose: str, holding: str | None) -> tuple[str, dict]:
        """What someone does while nothing is asked of them, by the state they are in."""
        if pose == "down":
            return "die", {"anim_offset": HELD}
        if pose in {"cover", "kneel"}:
            return "crouch_cover", {}
        if pose == "ready":
            return role.stance(holding), {}
        return "idle", {}

    def _close(self, shot: Shot, lines: list[dict] | None = None) -> Shot:
        """Fix the shot's length, fill everyone's time to its end and remember where they are."""
        shot.lines = list(lines or [])
        if shot.cut:
            shot.frames = max([shot.cut] + [timeline.cursor for timeline in shot.actors.values()])
        else:
            shot.frames = max(shot.busy_until() + 8, self._need(shot.lines), 48)
        for role_id, timeline in shot.actors.items():
            action, extra = self._rest(timeline.role, shot.poses[role_id], timeline.holding)
            timeline.until(shot.frames, action, **extra)
            self.place.spots[role_id].update(x=timeline.x, facing=timeline.facing, holding=timeline.holding,
                                             pose=shot.poses[role_id])
        if shot.place is not None:
            self._dress(shot)
        self.shots.append(shot)
        return shot

    def _dress(self, shot: Shot) -> None:
        """The props of the shot: the parked car, whatever stands in the street, weapons in hands."""
        place = self.place
        listed = {prop["id"] for prop in shot.props}
        if place.car and "car" not in listed:
            shot.props.append({"id": "car", "prop_id": place.car["asset"], "state": "default",
                               "at": [place.car["x"], place.ground], "exact_y": True})
        for slot, thing in place.things.items():
            shot.props.append({"id": slot, "prop_id": thing["asset"], "state": thing.get("state", "default"),
                               "at": [thing["x"], place.ground], "exact_y": True})
        for role_id, timeline in shot.actors.items():
            if timeline.holding:
                shot.props.append({"id": f"{role_id}_{timeline.holding}", "prop_id": timeline.holding,
                                   "state": "default", "holder": role_id})

    def _frame(self, shot: Shot, *xs: float, tight: bool = False) -> None:
        """Point the camera: wide on the given points, or tight when they fit a half-width view."""
        place = self.place
        if tight and max(xs) - min(xs) <= 96:
            shot.camera = ("tight", place.camera_x(*xs, view=VIEW_W // 2))
        else:
            shot.camera = ("fixed", place.camera_x(*xs))

    def _everyone(self, shot: Shot) -> list[float]:
        return [timeline.x for timeline in shot.actors.values()]

    # ---- the car

    def _car_asset(self, role: Role) -> str:
        if not role.vehicle:
            raise ScreenplayError(f"{role.id!r} has no vehicle in the cast")
        own = f"{role.vehicle}__{role.char_id}"
        return own if (LIBRARY / "props" / own / "prop.json").is_file() else role.vehicle

    @staticmethod
    def _car_meta(asset: str) -> dict:
        return _read(LIBRARY / "props" / asset / "prop.json")

    def _door(self, asset: str) -> tuple[int, int]:
        """(film frames the door sequence runs, offset from the car's middle to where the driver stands)."""
        sequence = self._car_meta(asset)["door_sequence"]
        return round(sequence["frames"] * FPS / sequence["fps"]), int(sequence["stand_offset"][0])

    def arrive(self, beat: dict) -> None:
        """The car rolls in from the right and stops; the driver opens the door and steps down."""
        role, place = self._role(beat), self.place
        asset = self._car_asset(role)
        door, stand = self._door(asset)
        car_x = place.landmarks.get(str(beat.get("at")), round(place.width * 0.42))
        lines = self._lines_of(beat)
        shot = self._open("calm", "vehicle")
        roll = 60
        shot.least = max(roll + 14 + door + 4, self._need(lines))
        out_at = shot.least - door - 2
        lit = place.dark
        shot.props.append({"id": "car", "prop_id": asset, "state": "driving_lights" if lit else "driving",
                           "at": [car_x + 290, place.ground], "exact_y": True})
        shot.events += [
            {"offset": 0, "op": "prop_move", "prop": "car", "to": [car_x, place.ground], "frames": roll, "ease": "out"},
            {"offset": roll, "op": "prop_state", "prop": "car", "state": "headlights_on" if lit else "occupied"},
            {"offset": roll + 10, "op": "prop_state", "prop": "car", "state": "occupied"},
            {"offset": out_at, "op": "prop_state", "prop": "car", "state": "exit_seq"},
        ]
        shot.sound(0, "suv_v8_loop.wav", 0.5, until=roll + 2)
        shot.sound(out_at + door // 3, "door_thunk.wav", 0.6)
        shot.camera = ("fixed", place.camera_x(car_x))
        self._close(shot, lines)
        place.car = {"owner": role.id, "asset": asset, "x": car_x}
        place.spots[role.id] = {"x": car_x + stand, "facing": -1, "holding": role.always_holds, "pose": "stand"}

    def leave(self, beat: dict) -> None:
        """The driver walks to the door, gets in, and the car pulls away to the left."""
        role, place = self._role(beat), self.place
        if not place.car:
            raise ScreenplayError(f"'leave' in {place.scene_id}: no car is parked here")
        asset, car_x = place.car["asset"], place.car["x"]
        door, stand = self._door(asset)
        lines = self._lines_of(beat)
        first, second = (lines[:1], lines[1:]) if len(lines) > 1 else (lines, [])

        walk = self._open("calm", "vehicle")
        me = walk.actors[role.id]
        start_x = me.x
        if me.holding:
            me.hold("idle", 14)
            me.holding = role.always_holds      # slung over the shoulder: the walk to the door is unarmed
        walk.poses[role.id] = "stand"
        me.go(car_x + stand).turn(-1).hold("idle", 8)
        if abs(start_x - car_x) > VIEW_W // 2 - 40:
            walk.camera = ("pan", place.camera_x(start_x), place.camera_x(car_x))
        else:
            walk.camera = ("fixed", place.camera_x(car_x))
        self._close(walk, first)

        del place.spots[role.id]
        away = self._open("calm", "vehicle")
        lit = place.dark
        lamps, go = door + 8, door + 24
        away.least = max(go + 84, self._need(second))
        away.props.append({"id": "car", "prop_id": asset, "state": "default", "at": [car_x, place.ground],
                           "exact_y": True})
        away.events += [
            {"offset": 0, "op": "prop_state", "prop": "car", "state": "enter_seq"},
            {"offset": lamps, "op": "prop_state", "prop": "car", "state": "headlights_on" if lit else "occupied"},
            {"offset": go, "op": "prop_state", "prop": "car", "state": "driving_lights" if lit else "driving"},
            {"offset": go, "op": "prop_move", "prop": "car", "to": [car_x - 420, place.ground], "frames": 72,
             "ease": "in"},
        ]
        away.sound(door * 2 // 3, "door_thunk.wav", 0.6)
        away.sound(lamps, "suv_v8_loop.wav", 0.55, until=go + 84)
        away.camera = ("fixed", place.camera_x(car_x))
        self._close(away, second)
        place.car = None

    # ---- people moving and doing things

    def _target_x(self, role: Role, target, short: int = 0) -> int:
        """Scene x of a walk target: a landmark, the car, another person, or a share of the street."""
        place = self.place
        here = place.spots[role.id]["x"] if role.id in place.spots else 0
        if isinstance(target, (int, float)):
            return place.clamp(target * place.width if 0 < target <= 1 else target)
        target = str(target)
        if target in place.landmarks:
            x = place.landmarks[target]
        elif target in self.cast and target in place.spots:
            other = place.spots[target]["x"]
            return place.clamp(other - (1 if other > here else -1) * max(short, 40))
        elif target in {"car_door", "car", "cover", "car_tail"} and place.car:
            _, stand = self._door(place.car["asset"])
            x = place.car["x"] + (stand if target in {"car_door", "car"} else COVER_BEHIND_CAR)
        elif target in place.things:
            x = place.things[target]["x"]
        else:
            raise ScreenplayError(f"'{target}' is not a landmark, a person or a thing in {place.scene_id}; "
                                  f"landmarks here: {sorted(place.landmarks)}")
        return place.clamp(x - (1 if x > here else -1) * short)

    def _do(self, shot: Shot, role: Role, activity: str, least: int = 0) -> None:
        """Stage one activity for a person who is already where it happens."""
        me = shot.actors[role.id]
        pose = shot.poses[role.id]
        if activity in {"search", "pickup", "take", "use", "work", "refuel", "fix", "kneel"} and me.holding \
                and not role.always_holds and not role.shown_armed("pickup_low", me.holding):
            me.hold("idle", 10)          # the weapon is put away first: both hands are needed
            me.holding, pose = None, "stand"
        if activity in {"look", "watch", "listen"}:
            me.hold("look_around", max(least, role.length("look_around") if role.has("look_around") else 60))
        elif activity == "search":
            me.hold("look_around", 30).play("pickup_low", 30).hold("idle", 16).play("pickup_low", 30)
        elif activity in {"pickup", "take"}:
            me.play("pickup_low", 30).hold("use", 40)
        elif activity in {"use", "work", "refuel", "fix"}:
            me.hold("use", max(least, 64))
        elif activity == "kneel":
            me.play("kneel_down")
            pose = "kneel"
        elif activity in {"draw", "draw_gun", "draw_blade"}:
            weapon = {"draw_gun": role.weapon_of("gun"), "draw_blade": role.weapon_of("blade")}.get(
                activity, role.weapon_of("gun") or role.weapon_of("blade"))
            if not weapon:
                raise ScreenplayError(f"{role.id!r} has no such weapon to draw")
            if me.holding != weapon:
                me.holding = weapon
                me.play("draw_weapon", 8)
                shot.sound(max(0, me.cursor - role.length("draw_weapon") if role.has("draw_weapon") else 0),
                           "rifle_click.wav" if Role.is_gun(weapon) else "blade_draw.wav", 0.6)
            pose = "ready"
        elif activity == "holster":
            me.hold("idle", 10)
            me.holding, pose = role.always_holds, "stand"
        elif activity in {"aim", "guard", "ready"}:
            pose = "ready"
        elif activity in {"cover", "duck"}:
            pose = "cover"
        elif activity in {"stand", "rise", "lower"}:
            pose = "stand"
        elif activity == "turn":
            me.turn(-me.facing)
        elif activity in {"wait", "hold", ""}:
            pass
        elif activity == "reel":
            me.play("stagger", 20)
        else:
            raise ScreenplayError(f"unknown activity {activity!r}")
        shot.poses[role.id] = pose

    def _meanwhile(self, shot: Shot, beat: dict) -> None:
        for name, activity in (beat.get("meanwhile") or {}).items():
            if name not in shot.actors:
                raise ScreenplayError(f"meanwhile: {name!r} is not in this place")
            self._do(shot, self.cast[name], str(activity))

    @staticmethod
    def _carried(role: Role, armed) -> str | None:
        """The weapon in hand as someone comes into a place: named, or `true` for their gun or blade."""
        if armed is True:
            return role.weapon_of("gun") or role.weapon_of("blade")
        if armed:
            if str(armed) not in role.weapons:
                raise ScreenplayError(f"{role.id!r} does not carry {armed!r}")
            return str(armed)
        return role.always_holds

    def present(self, beat: dict) -> None:
        """Someone is already standing in the place when the sequence opens. Takes no screen time."""
        role, place = self._role(beat), self.place
        holding = self._carried(role, beat.get("armed"))
        x = self._target_x(role, beat.get("at", 0.6))
        place.spots[role.id] = {"x": x, "facing": 1 if beat.get("facing") == "right" else -1, "holding": holding,
                                "pose": "ready" if beat.get("aiming") else "stand"}

    def enter(self, beat: dict) -> None:
        """Someone walks into the place from the edge of the frame and stops."""
        role, place = self._role(beat), self.place
        side = 1 if beat.get("from", "right") == "right" else -1
        holding = self._carried(role, beat.get("armed"))
        if beat.get("toward"):
            other = self._spot(self._role(beat, "toward"))["x"]
            apart = int(beat.get("apart") or (GUN_RANGE if Role.is_gun(holding) else BLADE_RANGE))
            stop = place.clamp(other + side * apart)
        elif beat.get("to") is not None:
            stop = self._target_x(role, beat["to"])
        else:
            stop = place.clamp(place.width / 2 + side * 60)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "threat" if holding else "quiet"))
        camera_x = place.camera_x(*(self._everyone(shot) + [stop]))
        start = min(place.width - 2, camera_x + VIEW_W + 26) if side > 0 else max(2, camera_x - 26)
        me = Timeline(role, start, place.ground, -side, holding)
        shot.actors[role.id] = me
        shot.poses[role.id] = "ready" if beat.get("aiming", bool(holding)) else "stand"
        place.spots[role.id] = {"x": start, "facing": -side, "holding": holding, "pose": shot.poses[role.id]}
        me.hold("idle", int(beat.get("after", 10)))
        me.go(stop, beat.get("pace", "walk")).turn(-side)
        self._meanwhile(shot, beat)
        shot.camera = ("fixed", camera_x)
        self._close(shot, lines)

    def walk(self, beat: dict) -> None:
        """Someone walks to a landmark, the car, another person or a share of the street."""
        role, place = self._role(beat), self.place
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "quiet"))
        me = shot.actors[role.id]
        start = me.x
        if beat.get("by") is not None:
            goal = place.clamp(start + float(beat["by"]))
        else:
            goal = self._target_x(role, beat["to"], int(beat.get("short", 0)))
        if shot.poses[role.id] in {"cover", "kneel", "ready"}:
            shot.poses[role.id] = "stand"
        me.hold("idle", 8).go(goal, beat.get("pace", "walk"))
        if beat.get("then"):
            self._do(shot, role, str(beat["then"]))
        elif beat.get("face"):
            me.turn(1 if beat["face"] == "right" else -1)
        self._meanwhile(shot, beat)
        others = [x for name, x in ((n, t.x) for n, t in shot.actors.items()) if name != role.id]
        if abs(goal - start) > 110:
            shot.camera = ("pan", place.camera_x(start), place.camera_x(goal, *others) if others and
                           max(abs(goal - x) for x in others) < 230 else place.camera_x(goal))
        else:
            shot.camera = ("fixed", place.camera_x(start, goal))
        self._close(shot, lines)

    def act(self, beat: dict) -> None:
        """Someone does something where they stand: look, search, use, kneel, draw, take cover..."""
        role = self._role(beat)
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "quiet"))
        activity = str(beat.get("act") or beat["do"])
        self._do(shot, role, activity, self._need(lines))
        self._meanwhile(shot, beat)
        me = shot.actors[role.id]
        if beat.get("close"):
            self._frame(shot, *[x for x in self._everyone(shot) if abs(x - me.x) <= 96], tight=True)
        else:
            # Everyone in view; alone, he shares the frame with the car when it is near.
            xs = self._everyone(shot)
            car = self.place.car
            if len(xs) == 1 and car and abs(car["x"] - me.x) < 150:
                xs.append(car["x"])
            self._frame(shot, *xs)
        self._close(shot, lines)

    def say(self, beat: dict) -> None:
        """Someone speaks. A tight two-shot when the listener is near, otherwise everyone in view."""
        role = self._role(beat)
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "tense"))
        me = shot.actors[role.id]
        rest, extra = self._rest(role, shot.poses[role.id], me.holding)
        # He gestures as he talks, unless that would mean lowering a weapon he is pointing.
        free = shot.poses[role.id] == "stand" and role.has("talk") and role.shown_armed("talk", me.holding)
        me.hold(rest, LEAD, **extra)
        me.hold("talk" if free else rest, max(24, self._need(lines) - LEAD - TAIL), **({} if free else extra))
        self._meanwhile(shot, beat)
        xs = self._everyone(shot)
        self._frame(shot, *xs, tight=len(xs) > 1 and not beat.get("wide"))
        self._close(shot, lines)

    def hold(self, beat: dict) -> None:
        """Nobody moves: a standoff, a pause, a look at what is left."""
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "tense"))
        if beat.get("mood") == "aftermath":
            for role_id, pose in shot.poses.items():
                if pose in {"ready", "cover"}:
                    shot.poses[role_id] = "stand"       # it is over: weapons come down
        self._meanwhile(shot, beat)
        xs = self._everyone(shot) or [self.place.width / 2]
        self._frame(shot, *xs, tight=bool(beat.get("close")))
        shot.least = 84
        self._close(shot, lines)

    def closeup(self, beat: dict) -> None:
        """A full-screen close-up picture: eyes, a hand on a trigger, a grip on a hilt."""
        plate = str(beat.get("plate") or "")
        if not (LIBRARY / "closeups" / plate).is_dir():
            raise ScreenplayError(f"no close-up {plate!r} in the library")
        lines = self._lines_of(beat)
        shot = self._open("closeup", "closeup")
        shot.extra["closeup_plate"] = plate
        shot.least = 72
        if beat.get("sound"):
            shot.sound(8, str(beat["sound"]), 0.3, until=10_000)
        shot.sound(2, "tension_hit.wav", 0.5)
        self._close(shot, lines)

    def place_thing(self, beat: dict) -> None:
        """Something stands in the street from now on (a barrel, a crate). Takes no screen time."""
        slot, asset = str(beat["thing"]), str(beat["asset"])
        if not (LIBRARY / "props" / asset).is_dir():
            raise ScreenplayError(f"no prop {asset!r} in the library")
        near = beat.get("near")
        if near in self.cast and near in self.place.spots:
            x = self.place.spots[near]["x"] + int(beat.get("offset", 34))
        else:
            x = self._target_x(next(iter(self.cast.values())), beat.get("at", 0.8))
        self.place.things[slot] = {"asset": asset, "x": self.place.clamp(x), "state": "default"}

    # ---- fights

    def _arm(self, shot: Shot, role: Role, kind: str) -> Timeline:
        """Make sure the attacker has the right weapon in hand and is in the ready pose."""
        me = shot.actors[role.id]
        weapon = role.weapon_of(kind)
        if not weapon:
            raise ScreenplayError(f"{role.id!r} has no {kind} in the cast")
        if me.holding != weapon:
            me.holding = weapon
            me.play("draw_weapon", 6)
        if shot.poses[role.id] in {"cover", "kneel"} and kind == "gun":
            me.hold(role.stance(weapon), 8)      # rises out of cover to fire
        shot.poses[role.id] = "ready"
        return me

    def _struck(self, shot: Shot, target: Role, at: int, outcome: str, push: int, gun: bool) -> None:
        """The other person's side of a landed frame: braced, dodging, hit, or going down."""
        victim = shot.actors[target.id]
        place = self.place
        pose = shot.poses[target.id]
        rest, extra = self._rest(target, pose, victim.holding)
        chest = [round(victim.x) - 10, place.ground - 46, 20, 20]
        if outcome == "miss":
            victim.until(at, rest, **extra)
            behind = round(victim.x) - push * (14 if pose == "cover" else -18)
            shot.effect(at, "wall_ricochet", 6, rect=[behind - 8, place.ground - 44, 16, 16], facing=push)
            shot.sound(at, "ricochet.wav", 0.55)
            return
        if outcome == "dodge":
            start = max(victim.cursor, at - 5)
            victim.until(start, rest, **extra)
            victim.play("dodge_back", 14)
            shot.effect(at, "wall_ricochet", 6, rect=[round(victim.x) + push * 18 - 8, place.ground - 44, 16, 16],
                        facing=push)
            shot.sound(at, "ricochet.wav" if gun else "whoosh.wav", 0.5)
            return
        if outcome == "parry":
            lands = target.landing("parry", 0.35) if target.has("parry") else 0
            victim.until(max(victim.cursor, at - lands), rest, **extra)
            victim.play("parry", 14)
            shot.effect(at, "parry_sparks", 6, rect=[round(victim.x) - push * 22 - 8, place.ground - 50, 16, 16],
                        facing=push, outcome="parry", target=target.id)
            shot.effect(at, "hit_stop", 3, outcome="parry", target=target.id)
            shot.effect(at, "screen_shake", 4)
            shot.sound(at, "blade_clash.wav", 0.92)
            return
        # hit or kill
        victim.until(at, rest, **extra)
        if shot.poses[target.id] in {"cover", "kneel"}:
            shot.poses[target.id] = "ready" if victim.holding else "stand"
        shot.effect(at, "hit_sparks", 8, rect=chest, facing=push)
        shot.effect(at, "armor_chips", 8, rect=[chest[0] + 2, chest[1] + 4, 16, 16], facing=push)
        shot.effect(at, "hit_flash", 3, actor=target.id)
        shot.effect(at, "hit_stop", 2)
        shot.effect(at, "screen_shake", 8 if outcome == "kill" else 4)
        shot.sound(at, "hit_impact.wav", 0.9)
        shot.sound(at, "impact_boom.wav", 0.7 if outcome == "kill" else 0.45)
        if outcome == "kill":
            victim.play("die", 16)
            shot.poses[target.id] = "down"
            shot.sound(victim.cursor - 6, "body_fall.wav", 0.7)
        else:
            victim.play("hit", 8).play("stagger")

    def shoot(self, beat: dict) -> None:
        """Gunfire: who fires at whom, how many shots, and what comes of it (miss, dodge, hit, kill),
        or at a thing that blows up and takes the people beside it with it."""
        role, place = self._role(beat), self.place
        self._spot(role)
        outcome = str(beat.get("result", "miss"))
        at_thing = beat.get("at") in place.things
        target = None if at_thing else self._role(beat, "at")
        if target is not None:
            self._spot(target)
        count = int(beat.get("shots", 2 if outcome == "miss" and not at_thing else 1))
        lines = self._lines_of(beat)
        gun = role.weapon_of("gun")
        fire = "shoot_rifle" if role.has("shoot_rifle") else "shoot"
        tight_on = lambda actor: ("tight", place.camera_x(actor.x + actor.facing * 28, view=VIEW_W // 2))  # noqa: E731

        # Once a fight is under way its shots are cut, not just shown. A volley that hits nobody
        # opens on the shooter alone before the street is shown. The one shot that decides the
        # fight stays on the shooter until the flash and cuts to the street on what it does.
        cut = place.fought and not beat.get("wide")
        volley = cut and count >= 2 and outcome in {"miss", "dodge"} and not at_thing
        decisive = cut and count == 1 and (at_thing or outcome == "kill")
        owed = 0
        if volley:
            opener = self._open("fight", "fight")
            self._meanwhile(opener, beat)
            me = self._arm(opener, role, "gun")
            me.until(max(me.cursor, 14), role.stance(gun))
            flash = self._fire(opener, role, me, fire, (me.x + me.facing * 400, place.ground - 30))
            opener.sound(flash, "gunshot_heavy.wav", 0.9)
            # Where it lands is out of this frame, but it lands all the same.
            self._struck(opener, target, flash + 1, "miss", me.facing, gun=True)
            opener.least = flash + 22
            opener.camera = tight_on(me)
            self._close(opener, lines[:1])
            lines, count = lines[1:], count - 1
        elif decisive:
            opener = self._open("fight", "fight")
            self._meanwhile(opener, beat)
            me = self._arm(opener, role, "gun")
            me.until(max(me.cursor, 34), role.stance(gun))       # a held breath on the sights
            flash = self._fire(opener, role, me, fire, (me.x + me.facing * 400, place.ground - 30), until=3)
            opener.sound(flash, "gunshot_heavy.wav", 0.95)
            opener.sound(flash + 8, "shell_casing.wav", 0.35)
            # The bullet arrives while the camera is still on the shooter; the cut shows it again
            # from the start, the way an editor overlaps an action across a cut.
            if at_thing:
                struck_x = place.things[beat["at"]]["x"]
                opener.effect(flash + 2, "explosion", 20, rect=[struck_x - 34, place.ground - 58, 68, 64])
            else:
                struck_x = round(opener.actors[target.id].x)
                opener.effect(flash + 2, "hit_sparks", 8, rect=[struck_x - 10, place.ground - 46, 20, 20],
                              facing=me.facing)
            opener.cut = flash + 3
            opener.camera = tight_on(me)
            self._close(opener, lines)
            owed, lines = max(0, self._need(lines) - opener.frames), []

        shot = self._open("fight", "fight")
        if not volley and not decisive:
            self._meanwhile(shot, beat)
        me = self._arm(shot, role, "gun")
        aim_x = place.things[beat["at"]]["x"] if at_thing else shot.actors[target.id].x
        if (aim_x - me.x) * me.facing < 0:
            me.turn(-me.facing)
        if decisive:
            # The bullet is already in the air: this shot opens on where it lands.
            if at_thing:
                self._explode(shot, str(beat["at"]), 2, beat.get("kills") or [], me.facing)
            else:
                self._struck(shot, target, 2, outcome, me.facing, gun=True)
            shot.least = owed
            count = 0
        else:
            me.until(max(me.cursor, 20), role.stance(gun))
        gap = max(role.length(fire) + 18, 46) if role.has(fire) else 46
        for number in range(count):
            last = number == count - 1
            wide_of = outcome in {"miss", "dodge"} or not last
            flash = self._fire(shot, role, me, fire, (aim_x + (me.facing * 30 if wide_of else 0), place.ground - 30))
            shot.sound(flash, "rifle_burst.wav" if count > 2 else "gunshot_heavy.wav", 0.9)
            shot.sound(flash, "shell_casing.wav", 0.35)
            if at_thing:
                if last:
                    self._explode(shot, str(beat["at"]), flash + 2, beat.get("kills") or [], me.facing)
            else:
                self._struck(shot, target, flash + 1, outcome if last else "miss", me.facing, gun=True)
            if not last:
                me.until(flash + gap - role.landing(fire, 0.2) if role.has(fire) else flash + gap, role.stance(gun))
        me.hold(role.stance(gun), 20)
        xs = self._everyone(shot) + ([aim_x] if at_thing else [])
        shot.camera = ("fixed", place.camera_x(me.x, aim_x) if max(xs) - min(xs) > VIEW_W - 60 else place.camera_x(*xs))
        self._close(shot, lines)
        place.fought = True

    def _fire(self, shot: Shot, role: Role, me: Timeline, fire: str, aim_at: tuple[float, float],
              until: int | None = None) -> int:
        """One shot from the shooter's gun. Returns the frame of the flash. With `until`, the recoil
        is only followed for that many frames past the flash (the shot is about to be cut)."""
        place = self.place
        start = me.cursor
        flash = start + (role.landing(fire, 0.2) if role.has(fire) else 1)
        if until is None:
            me.play(fire, 6)
        else:
            me.hold(fire if role.has(fire) else role.stance(me.holding), flash + until - start)
        forward, up = role.muzzle(fire)
        muzzle = [round(me.x) + me.facing * forward, place.ground - up]
        shot.effect(flash, "muzzle_flash", 3, rect=[muzzle[0] - 4, muzzle[1] - 4, 8, 8], facing=me.facing,
                    target_pt=[round(aim_at[0]), round(aim_at[1])])
        shot.effect(flash, "shell_eject", 14, rect=[round(me.x) + me.facing * 6, muzzle[1], 12, 32], facing=me.facing)
        return flash

    def _explode(self, shot: Shot, slot: str, at: int, kills: list, push: int) -> None:
        place = self.place
        thing = place.things[slot]
        shot.events += [
            {"offset": max(0, at - 4), "op": "prop_state", "prop": slot, "state": "damaged"},
            {"offset": at + 2, "op": "prop_state", "prop": slot, "state": "wrecked"},
        ]
        shot.effect(at, "explosion", 20, rect=[thing["x"] - 34, place.ground - 58, 68, 64])
        shot.effect(at, "screen_shake", 14)
        shot.sound(at, "explosion_big.wav", 0.95)
        shot.sound(at, "impact_boom.wav", 0.8)
        thing["state"] = "wrecked"
        for name in ([kills] if isinstance(kills, str) else list(kills)):
            victim = shot.actors[name]
            rest, extra = self._rest(victim.role, shot.poses[name], victim.holding)
            victim.until(at + 2, rest, **extra)
            victim.play("die", 16)
            shot.poses[name] = "down"

    def strike(self, beat: dict) -> None:
        """A blow with a blade: the attacker closes to reach, cuts, and the other parries, dodges,
        is hit, or is killed."""
        role, target, place = self._role(beat), self._role(beat, "at"), self.place
        self._spot(role)
        self._spot(target)
        outcome = str(beat.get("result", "parry"))
        lines = self._lines_of(beat)
        shot = self._open("fight", "fight")
        self._meanwhile(shot, beat)
        blade = role.weapon_of("blade")
        me = shot.actors[role.id]
        if blade:
            me = self._arm(shot, role, "blade")
        else:
            shot.poses[role.id] = "ready"     # a gun butt swung like a club
        victim = shot.actors[target.id]
        own = target.weapon_of("blade")
        if own and victim.holding != own and outcome in {"parry", "dodge"}:
            victim.holding = own
            victim.play("draw_weapon", 6)
            shot.poses[target.id] = "ready"
        side = 1 if victim.x > me.x else -1
        me.turn(side)
        victim.turn(-side)
        me.until(max(me.cursor, 10), role.stance(me.holding))
        reach_x = victim.x - side * BLADE_REACH
        gap = (reach_x - me.x) * side
        if gap > 3:
            me.go(reach_x, "run" if gap > 60 else "walk").turn(side)
            me.hold(role.stance(me.holding), 4)
        elif gap < -3:
            # The last exchange left them chest to chest: he gives a little ground, still facing him.
            me._add(role.act(role.stance(me.holding), me.holding), 6, to_x=reach_x)
        swing = me.cursor
        lands = swing + (role.landing("slash", 0.4) if role.has("slash") else 3)
        me.play("slash", 10)
        middle = round((me.x + side * 30 + victim.x) / 2)
        shot.effect(lands - 2, "slash_arc", 6, rect=[middle - 18, place.ground - 50, 36, 42], facing=side)
        shot.sound(max(swing, lands - 6), "sword_slash.wav", 0.9)
        shot.sound(max(swing, lands - 9), "whoosh.wav", 0.5)
        self._struck(shot, target, lands, outcome, side, gun=False)
        me.hold(role.stance(me.holding), 14)
        self._frame(shot, me.x, victim.x, tight=not beat.get("wide"))
        self._close(shot, lines)
        place.fought = True

    # ---- sequences that are not a place

    def vista(self, sequence: dict) -> None:
        """A slow pan across the map of the whole world: where we are, and what time it is."""
        scene = str(sequence["map"])
        if not (LIBRARY / "scenes" / scene).is_dir():
            raise ScreenplayError(f"no map {scene!r} in the library")
        lines = self._lines_of(sequence)
        forward = self.vistas % 2 == 0
        self.vistas += 1
        start, end = ([16, 4], [300, 160]) if forward else ([300, 160], [16, 4])
        total = max(132, self._need(lines))
        # A map shot may last eight seconds. A longer line is carried by two pans, end to end.
        parts = [total] if total <= SHOT_MAX else [total // 2, total - total // 2]
        covered = 0
        for index, frames in enumerate(parts):
            shot = Shot("vista", "establish")
            shot.extra["scene_id"] = scene
            shot.frames = frames
            a, b = covered / total, (covered + frames) / total
            shot.extra["pan_from"] = [round(start[axis] + (end[axis] - start[axis]) * a) for axis in (0, 1)]
            shot.extra["pan_to"] = [round(start[axis] + (end[axis] - start[axis]) * b) for axis in (0, 1)]
            covered += frames
            if sequence.get("time") == "night":
                shot.effect(0, "night_grade", frames)
            for weather in sequence.get("weather") or []:
                kind = {"rain": "rain", "dust": "dust_haze", "snow": "snow"}.get(weather)
                if kind:
                    shot.effect(0 if index else 6, kind, frames - (0 if index else 6))
            if sequence.get("sound") and index == 0:
                shot.sound(30, str(sequence["sound"]), 0.5)
            shot.lines = lines if index == 0 else []
            self.shots.append(shot)

    def drive(self, sequence: dict) -> None:
        """Shots from the road: through the windscreen, from the saddle, from behind the bike."""
        views = {
            "cockpit": ("fpv_drive", "suv_yaw"), "mirror": ("fpv_drive", "discover"), "brake": ("fpv_drive", "react"),
            "road": ("fpv_drive", "suv_landmarks"), "pursuer": ("moto_chase", "chase_a"),
            "pursuer_again": ("moto_chase", "chase_b"), "saddle": ("moto_fpv", "cruiser"),
        }
        for beat in sequence["beats"]:
            view = str(beat.get("view", "cockpit"))
            if view not in views:
                raise ScreenplayError(f"unknown drive view {view!r}; known: {sorted(views)}")
            lines = self._lines_of(beat)
            shot = Shot("drive", "road")
            shot.extra["shot_type"], shot.extra["drive_tag"] = views[view]
            shot.frames = max(120, self._need(lines))
            ahead = beat.get("ahead")
            if view in {"pursuer", "pursuer_again"}:
                # The rider's quarry: the hero's car ahead, closing.
                far, near = (36.0, 13.0) if view == "pursuer" else (70.0, 34.0)
                shot.extra["lead"] = ("wasteland_suv_rear", 1.75, [(0, far), (shot.frames - 1, near)])
            elif view == "brake":
                # The bike cannot stop: it comes past on the left and shoots ahead.
                third = shot.frames // 3
                shot.extra["lead"] = ("raider_moto_rear", -1.75, [(0, 0.5), (third + 28, 0.5), (third + 30, 2.6),
                                                                (third + 64, 16.0), (shot.frames - 1, 46.0)])
            elif ahead:
                shot.extra["lead"] = (str(ahead), 1.75, [(0, 40.0), (shot.frames - 1, 30.0)])
            shot.lines = lines
            self.shots.append(shot)

    # ---- running the screenplay

    BEATS = {
        "arrive": "arrive", "leave": "leave", "enter": "enter", "walk": "walk", "say": "say",
        "hold": "hold", "standoff": "hold", "closeup": "closeup", "shoot": "shoot", "strike": "strike",
        "place": "place_thing", "present": "present",
    }

    def stage(self) -> None:
        """Walk the screenplay once, with spoken lengths already known, and stage every shot."""
        for sequence in self.play["sequences"]:
            kind = sequence.get("type", "scene")
            if kind == "vista":
                self.vista(sequence)
            elif kind == "drive":
                self.drive(sequence)
            elif kind == "scene":
                self.place = Place(str(sequence["place"]))
                if sequence.get("time"):
                    self.place.time = str(sequence["time"])
                for beat in sequence["beats"]:
                    verb = str(beat.get("do", ""))
                    handler = getattr(self, self.BEATS[verb]) if verb in self.BEATS else self.act
                    handler(beat)
                    if beat.get("offscreen"):
                        # A sound from outside the frame, part-way through the beat's last shot.
                        heard = beat["offscreen"]
                        last = self.shots[-1]
                        last.sound(round(last.frames * float(heard.get("at", 0.5))), str(heard["sound"]),
                                   float(heard.get("volume", 0.55)))
            else:
                raise ScreenplayError(f"unknown sequence type {kind!r}")



# ---------------------------------------------------------------- shots -> story spec -> stage

CALM_LONG = ("establish_wide", "standoff_dialogue", "dramatic_tableau")      # 3.5 to 8 s
CALM_ANY = ("front_approach", "over_shoulder_back")                         # any length
FIGHT = ("side_scroll_combat", "melee_clash")                               # 1 to 8 s
MOODS = {
    "establish": "establish_space", "vehicle": "vehicle_transition", "threat": "reveal_threat",
    "fight": "action_exchange", "closeup": "reaction_closeup", "road": "route_progress",
    "aftermath": "aftermath_payoff", "quiet": "tension_probe", "tense": "tension_probe",
}


def _label(shot: Shot, before: list[str]) -> str:
    """The compiler's shot type: a pacing label. Picked so its length rule holds and no label runs three times."""
    if shot.kind == "vista":
        return "iso_vista"
    if shot.kind == "drive":
        return shot.extra["shot_type"]
    if shot.kind == "closeup":
        return "closeup_plate"
    if shot.kind == "fight" and 24 <= shot.frames <= SHOT_MAX:
        options = FIGHT
    elif 84 <= shot.frames <= SHOT_MAX:
        options = CALM_LONG + CALM_ANY
    else:
        options = CALM_ANY
    return next(option for option in options if not before or before[-1] != option)


def build_spec(director: Director) -> tuple[dict, list[Shot]]:
    """The story spec the compiler takes, one beat per staged shot."""
    play, shots = director.play, director.shots
    if not shots:
        raise ScreenplayError("the screenplay stages no shots")
    theme = _read(ROOT / "themes" / play["theme"] / "theme.json")
    beats, labels = [], []
    props: dict[str, dict] = {}
    seen_calm = False
    for index, shot in enumerate(shots):
        if shot.kind == "fight" and not seen_calm:
            shot.kind = "calm"            # the compiler wants a still shot before the first fight shot
        label = _label(shot, labels)
        if labels[-2:] == [label, label]:
            raise ScreenplayError(f"shot {index}: three {label} shots in a row; put a different kind of beat between them")
        labels.append(label)
        seen_calm = seen_calm or label in CALM_LONG + CALM_ANY + ("iso_vista",)
        beat = {"shot_type": label, "duration_s": shot.frames / FPS,
                "narrative_role": MOODS.get(shot.mood, "tension_probe"), "actors": [], "props": []}
        beat.update({key: value for key, value in shot.extra.items() if key not in {"shot_type", "lead"}})
        if shot.place is not None:
            beat["scene_id"] = shot.place.scene_id
            for role_id, timeline in shot.actors.items():
                first = timeline.tracks[0]
                beat["actors"].append({"id": role_id, "char_id": timeline.role.char_id, "x": first["from"][0],
                                       "y": first["from"][1], "facing": first["facing"], "action": "idle"})
            beat["props"] = shot.props
            for prop in shot.props:
                props[prop["id"]] = {"prop_id": prop["prop_id"]}
        if shot.events:
            beat["events"] = sorted(shot.events, key=lambda event: event["offset"])
        if shot.sfx:
            beat["sfx"] = shot.sfx
        if "lead" in shot.extra:
            beat["lead"] = shot.extra["lead"]
        beats.append(beat)

    first, last = beats[0], beats[-1]
    first["card"] = {"kind": "title", "title": play["title"], "text": play.get("subtitle", ""), "frames": 80}
    ending = play.get("end_card") or {}
    last["chapter_end"] = True
    last["card"] = {"kind": "title", "title": ending.get("title", play["title"]), "text": ending.get("text", "未完待续"),
                    "frames": 72}
    last["narrative_role"] = "aftermath_payoff"
    beats.append({
        "shot_type": "establish_wide", "duration_s": 3.5, "scene_id": theme["scenes"][0], "actors": [], "props": [],
        "is_credits": True, "narrative_role": "credits",
        "card": {"kind": "title", "title": "片尾署名 · Credits",
                 "text": "画面与角色: SoundBook 像素工坊自制\n像素字体: Fusion Pixel Font by TakWolf (OFL-1.1)", "frames": 76},
    })

    # Road shots: mileage, engine sound and dust come from the shared drive presets.
    _attach_drives(beats)
    cursor = 0
    for beat in beats:
        frames = max(24, round(float(beat["duration_s"]) * FPS))
        drive = beat.get("drive_fpv")
        if isinstance(drive, dict):
            drive["traffic"] = False            # an empty road; `lead` is the one vehicle a shot is about
            if beat["shot_type"] == "moto_fpv":
                drive["cockpit"] = True
            if drive.get("mode") == "car_fpv" and drive.get("vehicle_id") == "offroad_suv":
                drive["vehicle_id"] = "wasteland_suv"
                drive.pop("camera_height_m", None)
            lead = beat.pop("lead", None)
            if lead:
                sprite, lane_m, keys = lead
                drive["lead_car"] = {"sprite": sprite, "x_m": lane_m, "ahead_keyframes": [
                    {"frame": cursor + offset, "value": metres} for offset, metres in keys]}
        beat.pop("lead", None)
        cursor += frames
    spec = {"theme_id": play["theme"], "strict_director": False, "include_credits": False,
            "cast": {role_id: {"char_id": role.char_id} for role_id, role in director.cast.items()},
            "props": props, "beats": beats}
    if play.get("bgm"):
        spec["bgm"] = play["bgm"]
    spec["bgm_volume"] = float(play.get("bgm_volume", 0.2))
    return spec, shots


def _camera(kind: tuple, ground: int) -> dict:
    if kind[0] == "tight":
        y = ground - 82
        return {"landscape": {"zoom": 2, "x": kind[1], "y": y}, "portrait": {"zoom": 2, "x": kind[1] + 35, "y": 150}}
    camera = {"landscape": {"zoom": 1, "x": kind[1], "y": CAMERA_Y}, "portrait": {"zoom": 1, "x": kind[1] + 70, "y": 0}}
    if kind[0] == "pan":
        camera["landscape"]["pan_from"] = [kind[1], CAMERA_Y]
        camera["landscape"]["pan_to"] = [kind[2], CAMERA_Y]
        camera["portrait"]["pan_from"] = [kind[1] + 70, 0]      # the upright frame travels the same way
        camera["portrait"]["pan_to"] = [kind[2] + 70, 0]
    return camera


def finish_stage(stage_path: Path, shots: list[Shot], engine: str) -> dict:
    """Put the staged tracks, cameras, captions and voices into the compiled stage."""
    stage = _read(stage_path)
    captions, voices = [], []
    voice_dir = stage_path.parent / "voice"
    for compiled, shot in zip(stage["shots"], shots):
        start = compiled["start_frame"]
        if compiled["end_frame"] - start != shot.frames:
            raise ScreenplayError(f"{compiled['id']}: compiled {compiled['end_frame'] - start} frames, staged {shot.frames}")
        listed = {actor["id"]: actor for actor in compiled["actors"]}
        for role_id, timeline in shot.actors.items():
            listed[role_id]["tracks"] = [{**track, "start_frame": start + track["start_frame"],
                                         "end_frame": start + track["end_frame"]} for track in timeline.tracks]
        if shot.camera is not None:
            compiled["camera"] = _camera(shot.camera, shot.place.ground)
        cursor = start + LEAD
        for line in shot.lines:
            frames = round(line["seconds"] * FPS)
            captions.append({"start_frame": cursor, "end_frame": min(stage["total_frames"] - 1, cursor + frames + 4),
                             "text": line["text"], "kind": line["kind"]})
            if line.get("file"):
                voice_dir.mkdir(exist_ok=True)
                name = f"line_{len(voices):03d}.wav"
                shutil.copyfile(line["file"], voice_dir / name)
                voices.append({"file": f"voice/{name}", "start_ms": round(cursor * 1000 / FPS), "volume": 1.0,
                               "role": "speech"})
            cursor += frames + 8
    stage["captions"] = captions
    stage["audio_tracks"] = stage["audio_tracks"] + voices
    stage["voice_engine"] = engine
    validate_stage_v2(stage, stage_path.parent)
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return stage


def direct(play: dict, out_dir: Path, *, voice: str = "moss", only: tuple[int, int] | None = None,
           voiced: dict[str, Path] | None = None) -> tuple[Path, dict]:
    """Screenplay -> stage.json in out_dir. Returns (stage path, summary).

    `voiced` maps a line's text to a WAV that already exists (the render workflow synthesizes the
    manifest's lines before the stage is prepared); lines found there are not synthesized again.
    """
    out_dir = Path(out_dir).resolve()
    director = Director(play)
    spoken = director.collect_lines()
    language = str(play.get("language", "zh"))
    ready = [line for line in spoken if (voiced or {}).get(line["text"].strip())]
    for line in ready:
        line["file"] = Path(voiced[line["text"].strip()])
        line["seconds"] = voice_lines.wav_seconds(line["file"])
    engine = voice_lines.speak([line for line in spoken if "file" not in line], language=language, engine=voice)
    if ready:
        engine = "manifest" if len(ready) == len(spoken) else f"manifest+{engine}"
    director.stage()
    if only:
        director.shots = director.shots[only[0]:only[1] + 1]
    spec, shots = build_spec(director)
    out_dir.mkdir(parents=True, exist_ok=True)
    stage_path = compile_story(spec, out_dir, mode="production")
    stage = finish_stage(stage_path, shots, engine)
    summary = {"shots": len(shots), "frames": stage["total_frames"], "seconds": round(stage["total_frames"] / FPS, 1),
               "lines": len(spoken), "voice": engine}
    return stage_path, summary


def _spoken(text: str) -> str:
    """A line reduced to what is said aloud: no spaces, no punctuation."""
    return "".join(ch for ch in text if ch.isalnum())


def voices_for_lines(lines: list[str], tracks: list[tuple[str, Path]], join_dir: Path) -> dict[str, Path]:
    """Match every screenplay line, in order, to the voices a manifest already holds.

    The control plane cleans each line for the audience and splits it into sentences before it
    is synthesized, so a line is matched on what is spoken (letters only) and may be made up of
    several tracks in a row; their WAVs are then joined into one.
    """
    spoken = [(_spoken(text), path) for text, path in tracks]
    voiced: dict[str, Path] = {}
    cursor = 0
    for line in lines:
        want = _spoken(line)
        if not want or line in voiced:
            continue
        for start in range(cursor, len(spoken)):
            joined, end = "", start
            while end < len(spoken) and len(joined) < len(want):
                joined += spoken[end][0]
                end += 1
            if joined == want:
                files = [path for _, path in spoken[start:end]]
                voiced[line] = files[0] if len(files) == 1 else voice_lines.join_wavs(
                    files, join_dir / f"line_{len(voiced):03d}.wav")
                cursor = end
                break
    return voiced


def stage_from_manifest(doc: dict, media_root: Path, stage_path: Path | None = None) -> dict:
    """The render workflow's entry: a manifest with pixel_stage_version 3 carries a screenplay.

    The stage, its library and its voices are written next to stage_path; the stage is returned.
    Lines the workflow has already synthesized (audio_tracks with a file) are used as they are.
    """
    play = doc.get("screenplay")
    if not isinstance(play, dict):
        raise ScreenplayError("a pixel_stage_version 3 manifest needs a screenplay")
    out_dir = Path(stage_path).resolve().parent if stage_path else Path(media_root) / "pixel_stage"
    tracks = []
    for track in doc.get("audio_tracks") or []:
        text = str(track.get("caption_text") or track.get("tts_text") or "").strip()
        if text and track.get("file"):
            path = Path(track["file"])
            path = path if path.is_absolute() else Path(media_root) / path
            if path.is_file():
                tracks.append((text, path))
    lines = [line["text"].strip() for line in Director(play).collect_lines()]
    voiced = voices_for_lines(lines, tracks, out_dir / "voice_joined")
    engine = str(doc.get("tts_engine") or "none").lower()
    path, _ = direct(play, out_dir, voice=engine if engine in {"moss", "edge"} else "none", voiced=voiced)
    return _read(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("screenplay", type=Path)
    parser.add_argument("--out", type=Path, help="folder for the stage and the film (default output/screenplays/<name>)")
    parser.add_argument("--voice", choices=("moss", "edge", "none"), default="moss")
    parser.add_argument("--only", help="first-last shot index: stage and render only those shots")
    parser.add_argument("--no-render", action="store_true", help="stop after stage.json")
    parser.add_argument("--aspect", choices=("landscape", "portrait"), default="landscape")
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    play = _read(args.screenplay)
    out_dir = args.out or OUT / args.screenplay.stem
    only = None
    if args.only:
        first, _, last = args.only.partition("-")
        only = (int(first), int(last or first))
    stage_path, summary = direct(play, out_dir, voice=args.voice, only=only)
    summary["stage"] = str(stage_path)
    if not args.no_render:
        ffmpeg = args.ffmpeg or find_ffmpeg()
        video = out_dir / (args.screenplay.stem + ("" if args.aspect == "landscape" else "_portrait") + ".mp4")
        render(stage_path, video, args.aspect, args.godot or find_godot(), ffmpeg, out_dir / "render_qc.json",
               output_mode="production", shot_cache_dir=out_dir / "shot_cache", render_mode="pixel")
        picture = audit_rendered_video(video, _read(stage_path), ffmpeg)
        summary.update(video=str(video), frames_ok=picture.get("frames_ok"), corrupt=picture.get("corrupt"),
                       black_frames=picture.get("black_frames") or [], audio=audio_report(ffmpeg, video))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
