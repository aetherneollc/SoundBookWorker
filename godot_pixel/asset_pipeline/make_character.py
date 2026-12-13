#!/usr/bin/env python3
"""A character from a written description: reference picture, weapon pictures, action clips, sprites.

    python asset_pipeline/make_character.py asset_pipeline/casting/<char_id>.json [--plan] [--budget USD] [--review PNG]

The casting file says who the character is: appearance in words, the weapons carried, lead or
support. From that this draws a side-view reference picture, edits it once per weapon, films
every action of the character's kit with an image-to-video model, checks each clip and films a
bad one once more, and traces the good clips into library/characters/<char_id>/ with
gen_traced_character. Frame ranges are found from the motion in the clips; nothing is hand-picked.

Everything paid for stays in asset_pipeline/.cache, so running this again costs nothing, and the
finished sprite sheets never need the video model again. --plan lists the clips and their price
without spending, --pictures stops after the reference pictures (a few cents) so they can be looked
at first. --budget is the most the fal ledger may reach in total.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(ROOT))

import gen_traced_character as tracer  # noqa: E402
import sprite_finish  # noqa: E402
from providers import fal_client, fal_video, gemini_client  # noqa: E402

CASTING = PIPELINE / "casting"
TRACED = PIPELINE / "traced"
VIDEO_MODEL = "fal-ai/kling-video/v2.1/standard/image-to-video"
CLIP_SECONDS = 5
# The video models a clip may be filmed with, cheapest first. A first take is made with the
# cheapest the casting allows ("video": "economy" or "standard", or PIXEL_VIDEO_TIER). A take
# that fails the checks is made again with the same model steered differently ("again"), and a
# clip the character cannot do without (ALWAYS) gets a third take with the next model up: the
# dear model is only paid for what the cheap one cannot do twice running. "economy" films at
# 512p, which is still four times the height of the sprite it is traced into.
VIDEO_TIERS = {
    "economy": {"model": "fal-ai/minimax/hailuo-02-fast/image-to-video", "seconds": 6,
                "options": {"prompt_optimizer": False}, "again": {"prompt_optimizer": True}},
    "standard": {"model": VIDEO_MODEL, "seconds": CLIP_SECONDS, "options": {"negative_prompt": ""},
                 "again": {"cfg_scale": 0.65}},
}
DEFAULT_TIER = "economy"
# Raised when the checks on a clip or the wording of the clips change. A clip looked over under
# an older number is looked over again the next time its character is made or added to: one
# that today's checks refuse is filmed again, once, with today's wording. It is also how a
# stored character gets sheets traced the way sheets are traced today: going over it again
# builds them anew from the clips it already has (3: the cell fits what the sprite holds, and
# the sheet measures how far its blade reaches).
CHECKS = 4
# Clips a character has whatever the story (a body that can stand, walk, fight with what it
# carries, be hit and fall), and the engine actions the others give: with "needs" in the casting
# an optional clip is filmed only when the story uses one of its actions.
ALWAYS = {"plain": {"look", "stride"}, "rifle": {"shoot", "walk"}, "blade": {"guard", "slash", "parry", "walk"},
          "first": {"hit", "fall"}}
REFERENCE_SIZE = (832, 1024)
# Clips are filmed on a wide stage so a lunge, a levelled gun or a body falling flat stays in frame.
STAGE_SIZE = (1344, 768)
FIGURE_SHARE = 0.66           # standing height of the figure as a share of the stage height
FLOOR_SHARE = 0.90
AVOID = ("camera movement, zoom, pan, background change, scenery, floor shadow, blur, text, second person, "
         "opponent, projectile, flying object, impact flash, sparks, motion streak, explosion, blood")

LOOK = ("2D side-scrolling game character art, clean cel-shaded illustration with bold dark outlines and flat "
        "colours, crisp shapes, natural human anatomy and age-appropriate head and limb proportions, "
        "no chibi stylization, no gradients, no blur. ")
POSE = ("Full body from head to feet, exact side profile view facing right, standing upright and relaxed with "
        "{his} arms at {his} sides, centred, the whole figure about three quarters of the image height. "
        "Plain flat solid {backdrop} background, no floor, no shadow, no text, nothing else in the picture.")
KEEP = ("Keep this exact character, the same art style, the same side profile view facing right and the same "
        "plain {backdrop} background. ")
POSE_KEEP = ("Keep this exact character, the same clothes and colours, the same art style, exact side profile "
             "view facing right, the same plain {backdrop} background, full body, same size in the frame. ")
CARRY = {
    "rifle": "{He} now holds {weapon} in both hands at low ready, pointing forward and down to the right.",
    "blade": "{He} now holds {weapon} in {his} right hand, drawn, the blade pointing forward and down to the "
             "right, away from {his} body.",
}
STILL = "The camera is completely still and locked, side view, the plain {backdrop} background never changes. "
# A video model asked for someone being hit likes to draw what hits him: the other man's blade,
# a spear, a burst of light. All of it would be traced into the sprite, so the clips ask for the
# reaction alone and say that nothing else is in the picture. (Gunfire is the exception: it is
# wanted in the clip, to time the shot by, and taken out by the tracer.)
ALONE = (" {Who} is the only thing in the picture from start to finish: no other person, nothing flies or "
         "reaches in from outside, and no flash, spark, streak, smoke, dust or blood is drawn.")
TRACK = ("Side-view tracking shot. {Who} {motion}. The camera travels with {him} so {he} stays in the centre of "
         "the frame at the same size. Plain {backdrop} background the whole time.")

# Every clip of a kit: what happens in it, whether the actor travels, and where on the stage the
# figure starts (0.5 is the middle; a fall needs room behind, a lunge or a gun room in front).
PLAIN_CLIPS = {
    "look": {"still": "{Who} stands in place and breathes. {He} slowly turns {his} head to look over {his} "
                      "shoulder towards the camera, then looks ahead again. {His} feet do not move."},
    "stride": {"motion": "strides forward to the right with long confident steps at a brisk walking pace, arms "
                         "swinging naturally, heel striking first"},
    "run": {"motion": "runs forward to the right at a steady jog, arms pumping, knees lifting"},
    "talk": {"still": "{Who} stands in place and talks to someone in front of {him} on the right: {he} nods, "
                      "raises one hand and gestures as {he} speaks, then lowers the hand again. {His} feet do "
                      "not move."},
    "pickup": {"still": "{Who} bends {his} knees and crouches down, reaches to the ground in front of {him} "
                        "with one hand, picks up a small object, stands back up and looks at it in {his} hand."},
    "kneel": {"still": "{Who} drops down onto one knee, lowers {his} head and stays kneeling, one hand resting "
                       "on the raised knee. {He} stays kneeling."},
    "hit": {"still": "{Who} suddenly flinches hard as if something had hit {his} shoulder: the shoulder jerks "
                     "back, {he} staggers one step backwards, then steadies {him}self and stands {his} ground. "
                     "{He} stays on {his} feet.", "place": 0.56},
    "fall": {"still": "{Who} suddenly jerks as if hit in the chest, {his} knees give way and {he} collapses "
                      "where {he} stands onto {his} back, then lies still.", "place": 0.64},
}
RIFLE_CLIPS = {
    "shoot": {"still": "{Who} raises {his} {arm} to {his} shoulder, aims to the right and {fires}, then lowers "
                       "the {arm}. {His} feet stay planted.", "place": 0.42, "gunfire": True},
    # "pose": the clip is nothing but a pose that is held, so it is first tried as one picture
    # (an image edit, a tenth of the price of the cheapest clip) and only filmed if that fails.
    "kneel": {"still": "{Who} drops quickly onto {his} right knee, raises {his} {arm} to {his} shoulder, aims "
                       "to the right and holds the aim. {He} stays kneeling.", "place": 0.42,
              "pose": "{He} is down on {his} right knee, {arm} raised to {his} shoulder, aiming to the right."},
    "walk": {"motion": "walks forward to the right at a steady pace holding {his} {arm} in both hands at low "
                       "ready, alert"},
    "run": {"motion": "runs forward to the right holding {his} {arm} in both hands across {his} chest, knees "
                      "lifting"},
    "hit": {"still": "{Who} suddenly flinches hard as if something had hit {his} upper arm: the shoulder "
                     "jerks back, {he} staggers one step backwards, then steadies {him}self and stands {his} "
                     "ground, still holding {his} {arm}. {He} stays on {his} feet.", "place": 0.56},
    "fall": {"still": "{Who} suddenly jerks as if hit in the chest, drops {his} {arm}, {his} knees give way and "
                      "{he} collapses where {he} stands onto {his} back, then lies still.", "place": 0.64},
}
BLADE_CLIPS = {
    "guard": {"still": "{Who} raises {his} {arm} into a fighting guard stance, the blade held in front of {him} "
                       "pointing up and forward, knees bent, and holds the stance, breathing. {His} feet stay "
                       "planted.", "place": 0.46},
    "slash": {"still": "{Who} lunges half a step forward and swings {his} {arm} in one fast powerful cut from "
                       "above {his} shoulder down and forward to the right, then pulls back to where {he} "
                       "started and stands ready.", "place": 0.42},
    "parry": {"still": "{Who} snaps {his} {arm} up across {his} body into a high block and braces as if stopping "
                       "a heavy blow: {he} is jolted back a little, holds the block, then lowers the {arm} and "
                       "stands ready. {His} feet barely move. The {arm} stays in {his} hand the whole time.",
              "place": 0.5},
    "dodge": {"still": "{Who} jerks {his} upper body back and hops one short step backwards as if avoiding a "
                       "blow, then steps forward again to where {he} started and stands ready.",
              "place": 0.56},
    "walk": {"motion": "walks forward to the right at a steady pace holding {his} {arm} low at {his} side, alert"},
    "run": {"motion": "charges forward to the right at a run holding {his} {arm} ready at {his} side"},
    "hit": {"still": "{Who} suddenly flinches hard as if something had struck {his} chest: the shoulder jerks "
                     "back, {he} staggers one step backwards, then steadies {him}self and stands {his} ground, "
                     "still holding {his} {arm}. {He} stays on {his} feet.", "place": 0.56},
    "fall": {"still": "{Who} suddenly jerks as if struck in the chest, drops {his} {arm}, {his} knees give way "
                      "and {he} collapses where {he} stands onto {his} back, then lies still.", "place": 0.64},
}
KIT_CLIPS = {"rifle": RIFLE_CLIPS, "blade": BLADE_CLIPS}
# Held-cube clips. `{marker_color}` is chosen so it is not already a colour of the costume.
# The tracer measures that cube and erases it; the coordinate is never a fixed hand offset.
GRIP_CLIPS = {
    "grip_chest": {
        "hold": {"still": "{Who} stands in place, breathes, and talks, gripping a small solid {marker_color} "
                          "cube in a tightly clenched right fist at mid-chest height, close to the body. The elbow "
                          "is bent naturally and stays close to the ribcage, the forearm angles gently upward, and "
                          "the fingers curl tightly around the center of the cube. The arm does not stick straight "
                          "out. The palm is never open and never flat like a waiter tray. The cube stays at chest "
                          "height. {His} feet do not move."},
        "walk": {"motion": "walks forward to the right at a steady pace, gripping a small solid {marker_color} "
                           "cube in a tightly clenched right fist at mid-chest height close to the body, elbow bent "
                           "against the ribcage, forearm angled gently upward, fingers curled around the center of "
                           "the cube, never an open flat palm and never a stiff straight horizontal arm"},
    },
    "grip_forward": {
        "hold": {"still": "{Who} stands in place gripping a small solid {marker_color} cube in a tightly clenched "
                          "right fist. The elbow is bent naturally at about 95 to 115 degrees near the waist and "
                          "lower chest, the forearm angles forward and slightly up, and the fingers curl tightly "
                          "around the center of the cube. The arm is never a stiff horizontal zombie-straight line "
                          "and the palm is never an open flat tray. Then {he} uses the cube. {His} feet stay "
                          "planted.", "place": 0.42},
        "walk": {"motion": "walks forward to the right at a steady pace, gripping a small solid {marker_color} "
                           "cube in a tightly clenched right fist, elbow bent about 95 to 115 degrees near the waist, "
                           "forearm angled forward and slightly up, fingers curled around the center of the cube, "
                           "never a stiff straight horizontal arm and never an open flat palm", "place": 0.42},
    },
}

# The engine actions each clip is cut into. "pick" and "gait" are found by gen_traced_character.
_HIT = {"hit": {"static": True, "pick": "flinch", "max_s": 0.45},
        "stagger": {"static": True, "pick": "recover", "max_s": 0.9}}
_FALL = {"die": {"static": True, "pick": "collapse", "max_s": 1.6}}
_REST = {"static": True, "pick": "rest", "fps": 6, "loop": True, "pingpong": True}
PLAIN_ACTIONS = {
    "look": {"idle": _REST, "look_around": {"static": True, "max_s": 3.0, "most": 30}},
    "stride": {"walk": {"gait": "walk"}},
    "run": {"run": {"gait": "run"}},
    "talk": {"talk": {"static": True, "pick": "burst", "max_s": 2.4, "loop": True}},
    "pickup": {"pickup_low": {"static": True, "pick": "dip", "max_s": 1.6},
               "use": {"static": True, "pick": "after_dip", "optional": True}},
    "kneel": {"kneel_down": {"static": True, "pick": "burst", "max_s": 0.9},
              "crouch_cover": {"static": True, "pick": "settled", "count": 10, "fps": 6, "loop": True,
                               "pingpong": True}},
    "hit": _HIT,
    "fall": _FALL,
}
KIT_ACTIONS = {
    "rifle": {
        "shoot": {"idle": _REST,
                  "draw_weapon": {"static": True, "pick": "raise", "max_s": 0.6},
                  "aim_rifle": {"static": True, "pick": "aim", "fps": 8, "loop": True, "muzzle": True,
                                "pingpong": True},
                  "shoot_rifle": {"static": True, "pick": "fire", "loop": True, "muzzle": True,
                                  "contact": "front"}},
        "kneel": {"crouch_cover": {"static": True, "pick": "settled", "count": 10, "fps": 8, "loop": True,
                                   "muzzle": True, "pingpong": True}},
        "walk": {"walk": {"gait": "walk"}},
        "run": {"run": {"gait": "run"}},
        "hit": _HIT,
        "fall": _FALL,
    },
    "blade": {
        "guard": {"idle": _REST,
                  "draw_weapon": {"static": True, "pick": "burst", "max_s": 0.6},
                  "aim": {"static": True, "pick": "settled", "count": 10, "fps": 8, "loop": True,
                          "pingpong": True}},
        "slash": {"slash": {"static": True, "pick": "burst", "max_s": 0.9, "contact": "front"}},
        "parry": {"parry": {"static": True, "pick": "burst", "max_s": 0.7, "contact": "away"}},
        "dodge": {"dodge_back": {"static": True, "pick": "burst", "max_s": 0.8}},
        "walk": {"walk": {"gait": "walk"}},
        "run": {"run": {"gait": "run"}},
        "hit": _HIT,
        "fall": _FALL,
    },
}
GRIP_ACTIONS = {
    "grip_chest": {
        "hold": {
            "idle": _REST,
            "talk": {"static": True, "pick": "burst", "max_s": 2.4, "loop": True},
            "look_around": {"static": True, "max_s": 3.0, "most": 30},
        },
        "walk": {"walk": {"gait": "walk"}},
    },
    "grip_forward": {
        "hold": {
            "idle": _REST,
            "use": {"static": True, "pick": "burst", "max_s": 1.6, "loop": True},
            "talk": {"static": True, "pick": "burst", "max_s": 2.4, "loop": True},
            "look_around": {"static": True, "max_s": 3.0, "most": 30},
        },
        "walk": {"walk": {"gait": "walk"}},
    },
}


# ---------------------------------------------------------------- words

_MAGENTA_CLASH_WORDS = (
    "magenta", "purple", "violet", "pink", "fuchsia", "plum", "maroon", "burgundy", "lavender",
    "紫", "粉", "品红", "玫红", "绛", "枣红",
)


def _auto_backdrop(casting: dict) -> str:
    explicit = str(casting.get("backdrop") or "").strip()
    if explicit:
        return explicit
    appearance = str(casting.get("appearance") or "").lower()
    if any(token in appearance for token in _MAGENTA_CLASH_WORDS):
        return "bright lime green"
    return "magenta"


def wording(casting: dict, loadout: dict | None = None) -> dict:
    female = str(casting.get("gender", "m")).lower().startswith("f")
    he, him, his = ("she", "her", "her") if female else ("he", "him", "his")
    noun = casting.get("noun") or ("woman" if female else "man")
    words = {"he": he, "him": him, "his": his, "He": he.capitalize(), "His": his.capitalize(),
             "who": f"the {noun}", "Who": f"The {noun}", "backdrop": _auto_backdrop(casting)}
    if loadout:
        words.update(weapon=loadout["weapon"], arm=loadout.get("arm") or loadout["kind"],
                     fires=loadout.get("fires", "fires three single shots with recoil and small muzzle flashes"))
    return words


def clip_prompt(text: dict, words: dict) -> str:
    if "motion" in text:
        return TRACK.format(motion=text["motion"].format(**words), **words)
    return (STILL + text["still"] + ("" if text.get("gunfire") else ALONE)).format(**words)


# ---------------------------------------------------------------- the plan

def wanted_clips(casting: dict) -> list[dict]:
    """Every clip the character needs: file, start picture, prompt, the actions cut from it."""
    lead = casting.get("grade", "support") == "lead"
    loadouts = casting.get("loadouts", [])
    needs = set(casting["needs"]) if casting.get("needs") is not None else None

    essential: set[tuple[str, str]] = set()      # (sheet, clip) the character cannot do without

    def wanted(names: list[str], table: dict, always: set[str], used: set[str] | None = None) -> list[str]:
        """With `needs`, the clips every character has plus those the story uses an action of."""
        if needs is None:
            return names
        used = needs if used is None else used
        return [name for name in table if name in always or used & set(table[name])]

    # Someone who carries a weapon takes cover with it in hand: the empty-handed kneel is only
    # filmed when the story has them kneel down as such.
    plain_needs = None if needs is None else (needs - {"crouch_cover"} if loadouts else needs)

    jobs = []
    if casting.get("unarmed", True):
        names = ["look", "stride"] + (["run", "talk", "pickup"] if lead else []) + ([] if loadouts else ["hit", "fall"])
        always = ALWAYS["plain"] | (set() if loadouts else ALWAYS["first"])
        names = wanted(names, PLAIN_ACTIONS, always, plain_needs)
        essential |= {("base", name) for name in always}
        names += [name for name in casting.get("extras", []) if name not in names]
        names = [name for name in names if name not in casting.get("skip", [])]
        for name in names:
            jobs.append({"file": f"{name}.mp4", "sheet": "base", "reference": "reference.png",
                         "text": PLAIN_CLIPS[name], "words": wording(casting), "actions": PLAIN_ACTIONS[name]})
    for index, loadout in enumerate(loadouts):
        kind = loadout["kind"]
        names = {"rifle": ["shoot", "walk"], "blade": ["guard", "slash", "parry", "walk"]}[kind]
        if lead:
            names = names + {"rifle": ["run", "kneel"], "blade": ["dodge", "run"]}[kind]
        if index == 0:
            names = names + ["hit", "fall"]
        always = ALWAYS[kind] | (ALWAYS["first"] if index == 0 else set())
        names = wanted(names, KIT_ACTIONS[kind], always)
        essential |= {(loadout["prop"], name) for name in always}
        names = names + [name for name in loadout.get("extras", []) if name not in names]
        names = [name for name in names if name not in loadout.get("skip", [])]
        for name in names:
            jobs.append({"file": f"{loadout['prop']}.{name}.mp4", "sheet": loadout["prop"],
                         "reference": f"reference.{loadout['prop']}.png", "text": KIT_CLIPS[kind][name],
                         "words": wording(casting, loadout), "actions": KIT_ACTIONS[kind][name]})
    jobs.extend(_grip_jobs(casting))
    for job in jobs:
        job["essential"] = (job["sheet"], job["file"][:-4].rsplit(".", 1)[-1]) in essential
        job["prompt"] = clip_prompt(job["text"], job["words"])
        job["moving"] = "motion" in job["text"]
        job["place"] = float(job["text"].get("place", 0.5))
        if "pose" in job["text"] and casting.get("stills", True):
            job["picture"] = job["file"][:-4] + ".png"
            job["pose"] = (POSE_KEEP + job["text"]["pose"]).format(**job["words"])
    return jobs


def _grip_jobs(casting: dict) -> list[dict]:
    """Chest and forward cube clips for the actions named in ``casting['grip_variants']``."""
    requested = casting.get("grip_variants")
    if not isinstance(requested, dict) or not requested:
        return []
    marker_name, marker_rgb = sprite_finish.choose_marker_color(casting.get("appearance") or "")
    words = wording(casting)
    words["marker_color"] = marker_name
    rgb = [int(channel) for channel in marker_rgb]
    jobs = []
    for sheet, names in requested.items():
        if sheet not in GRIP_CLIPS:
            continue
        needed = {str(name) for name in names}
        for clip_name, text in GRIP_CLIPS[sheet].items():
            covered = [action for action in GRIP_ACTIONS[sheet][clip_name] if action in needed]
            if not covered:
                continue
            jobs.append({
                "file": f"{sheet}.{clip_name}.mp4",
                "sheet": sheet,
                "reference": "reference.png",
                "text": text,
                "words": dict(words),
                "actions": {action: GRIP_ACTIONS[sheet][clip_name][action] for action in covered},
                "marker_rgb": list(rgb),
            })
    return jobs


def sheet_spec(casting: dict, jobs: list[dict], good: set[str], pictures: frozenset[str] | set[str] = frozenset()) -> dict:
    """The tracer's sheets: for each look of the character, action -> how to cut it from which clip,
    or, for a job in `pictures`, the one picture its pose was drawn as."""
    sheets: dict[str, dict] = {"base": {}}
    for loadout in casting.get("loadouts", []):
        sheets[loadout["prop"]] = {}
    for job in jobs:
        sheets.setdefault(job["sheet"], {})
        if job["file"] not in good:
            continue
        for action, cut in job["actions"].items():
            if job["file"] in pictures:
                entry = {"still": job["picture"], "start": f"start/{job['file'][:-4]}.pose.png", "fps": 3, "loop": True,
                         "muzzle": bool(cut.get("muzzle"))}
            else:
                entry = {"clip": job["file"], **cut}
            if job.get("marker_rgb") is not None:
                entry["marker_rgb"] = [int(channel) for channel in job["marker_rgb"]]
            sheets[job["sheet"]].setdefault(action, entry)
    if not casting.get("unarmed", True) and casting.get("loadouts"):
        # Never seen without the first weapon: that look is the plain sheet, and the weapon's own
        # sheet repeats it so the player does not paste a second weapon into the hand.
        first = casting["loadouts"][0]["prop"]
        sheets["base"], sheets[first] = sheets[first], {}
    return sheets


# ---------------------------------------------------------------- pictures

def _data_uri(path: Path) -> str:
    buffer = io.BytesIO()
    Image.open(path).convert("RGB").save(buffer, format="JPEG", quality=94)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _head(picture: Image.Image, mask: np.ndarray) -> np.ndarray:
    """The head of a standing figure as a small grey picture, for comparing two drawings of it."""
    rows = np.nonzero(mask.any(1))[0]
    top, tall = int(rows.min()), float(rows.max() - rows.min() + 1)
    band = mask[top: top + int(tall * 0.16)]
    columns = np.nonzero(band.any(0))[0]
    crop = picture.convert("L").crop((int(columns.min()), top, int(columns.max()) + 1, top + int(tall * 0.16)))
    return np.asarray(crop.resize((24, 24), Image.BOX)).astype(np.float32)


def turned_around(base: Path, edited: Path) -> bool:
    """True when an edit has mirrored the figure: its head matches the original's mirror image better."""
    heads = []
    for path in (base, edited):
        picture = Image.open(path).convert("RGB")
        mask, _, _ = tracer.matte(np.asarray(picture).astype(np.float32))
        heads.append(_head(picture, mask))
    same = float(np.abs(heads[0] - heads[1]).mean())
    mirrored = float(np.abs(heads[0][:, ::-1] - heads[1]).mean())
    return mirrored < 0.8 * same


def figure_problems(path: Path, standing: bool = True) -> list[str]:
    """Why a reference picture cannot be used: it must be one whole figure on a flat backdrop."""
    frame = np.asarray(Image.open(path).convert("RGB")).astype(np.float32)
    height, width = frame.shape[:2]
    edge = np.concatenate([frame[:10].reshape(-1, 3), frame[-10:].reshape(-1, 3),
                           frame[:, :10].reshape(-1, 3), frame[:, -10:].reshape(-1, 3)])
    found = []
    if float(edge.std(axis=0).max()) > 24.0:
        found.append("backdrop is not one flat colour")
    backdrop = tracer.backdrop_of(frame)
    everything = np.sqrt(((frame - backdrop) ** 2).sum(-1)) > tracer.KEY_DISTANCE
    mask, _, _ = tracer.matte(frame)
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return found + ["no figure"]
    if mask.sum() < 0.9 * everything.sum():
        found.append("more than the one figure is in the picture")
    share = (ys.max() - ys.min() + 1) / height
    if not 0.45 <= share <= 0.97:
        found.append(f"figure is {share:.0%} of the picture height")
    if xs.min() <= 2 or xs.max() >= width - 3 or ys.min() <= 2 or ys.max() >= height - 3:
        found.append("figure is cut off by the picture edge")
    if standing and (xs.max() - xs.min() + 1) > 0.7 * (ys.max() - ys.min() + 1):
        found.append("figure is not standing upright")
    if standing:
        body_height = int(ys.max() - ys.min() + 1)
        head = xs[ys < ys.min() + max(1, round(body_height * 0.16))]
        if int(head.max() - head.min() + 1) > 0.32 * body_height:
            found.append("head silhouette is oversized for the full-body reference")
    return found


def reference_picture(casting: dict, folder: Path) -> tuple[Path, dict]:
    words = wording(casting)
    prompt = LOOK + casting["appearance"].strip() + " " + POSE.format(**words)
    out, seed = folder / "reference.png", int(casting.get("seed", 7000))
    if casting.get("keep_pictures") and out.is_file():
        problems = figure_problems(out)
        if problems:
            raise SystemExit(f"cached reference for {casting['char_id']} failed quality checks: {'; '.join(problems)}")
        return out, {"kept": out.name}
    problems: list[str] = []
    try:
        gemini_client.load_gemini_key()
        for attempt in range(2):
            gemini_client.gemini_t2i(prompt, aspect_ratio="1:1", seed=seed + attempt, out=out,
                                     tag=f"character-{casting['char_id']}-reference")
            problems = figure_problems(out)
            if not problems:
                return out, {"prompt": prompt, "seed": seed + attempt, "model": gemini_client.IMAGE_MODEL}
            print(f"Gemini reference seed {seed + attempt} rejected: {'; '.join(problems)}", flush=True)
    except gemini_client.GeminiKeyMissingError:
        pass
    except gemini_client.GeminiClientError as exc:
        print(f"Gemini reference failed: {type(exc).__name__}; trying the existing image provider", flush=True)
    for attempt in range(4):
        fal_client.klein_t2i(prompt, size=REFERENCE_SIZE, seed=seed + attempt, out=out,
                             tag=f"character-{casting['char_id']}-reference")
        problems = figure_problems(out)
        if not problems:
            return out, {"prompt": prompt, "seed": seed + attempt, "model": fal_client.T2I_MODEL}
        print(f"reference seed {seed + attempt} rejected: {'; '.join(problems)}", flush=True)
    raise SystemExit(f"no usable reference picture for {casting['char_id']}: {'; '.join(problems)}")


def armed_picture(casting: dict, loadout: dict, base: Path, folder: Path) -> tuple[Path, dict]:
    words = wording(casting, loadout)
    carry = loadout.get("carry") or CARRY[loadout["kind"]]
    prompt = (KEEP + carry + " Nothing else changes.").format(**words)
    out, seed = folder / f"reference.{loadout['prop']}.png", int(loadout.get("seed", casting.get("seed", 7000) + 100))
    if casting.get("keep_pictures") and out.is_file():
        return out, {"kept": out.name}
    base_frame = np.asarray(Image.open(base).convert("RGB")).astype(np.float32)
    base_mask, _, _ = tracer.matte(base_frame)
    base_rows = np.nonzero(base_mask.any(1))[0]
    base_height = float(base_rows.max() - base_rows.min() + 1)
    problems: list[str] = []
    for attempt in range(4):
        fal_client.klein_edit(prompt, [_data_uri(base)], size=Image.open(base).size, seed=seed + attempt, out=out,
                              tag=f"character-{casting['char_id']}-{loadout['prop']}")
        problems = figure_problems(out, standing=False)
        mask, _, _ = tracer.matte(np.asarray(Image.open(out).convert("RGB")).astype(np.float32))
        rows = np.nonzero(mask.any(1))[0]
        if len(rows) and abs((rows.max() - rows.min() + 1) / base_height - 1.0) > 0.12:
            problems.append("figure changed size")
        if len(rows) and float((mask ^ base_mask).sum()) < 0.03 * float(base_mask.sum()):
            problems.append("no weapon was added")
        if len(rows) and turned_around(base, out):
            problems.append("figure was turned to face the other way")
        if not problems:
            return out, {"prompt": prompt, "seed": seed + attempt, "model": fal_client.EDIT_MODEL}
        print(f"{loadout['prop']} seed {seed + attempt} rejected: {'; '.join(problems)}", flush=True)
    raise SystemExit(f"no usable {loadout['prop']} picture for {casting['char_id']}: {'; '.join(problems)}")


def stage_picture(reference: Path, place: float, out: Path) -> Path:
    """The first frame of a clip: the figure from a reference picture set on the wide flat stage."""
    picture = Image.open(reference).convert("RGB")
    frame = np.asarray(picture).astype(np.float32)
    backdrop = tuple(int(round(value)) for value in tracer.backdrop_of(frame))
    mask, _, _ = tracer.matte(frame)
    ys, xs = np.nonzero(mask)
    margin = 14
    box = (max(0, int(xs.min()) - margin), max(0, int(ys.min()) - margin),
           min(picture.width, int(xs.max()) + 1 + margin), min(picture.height, int(ys.max()) + 1 + margin))
    scale = STAGE_SIZE[1] * FIGURE_SHARE / float(ys.max() - ys.min() + 1)
    size = (max(1, round((box[2] - box[0]) * scale)), max(1, round((box[3] - box[1]) * scale)))
    figure = picture.crop(box).resize(size, Image.LANCZOS)
    # A soft-edged cut-out a little wider than the figure, so no rectangle of the old backdrop shows.
    cover = Image.fromarray((mask * 255).astype(np.uint8)).crop(box)
    cover = cover.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(3)).resize(size, Image.LANCZOS)
    # Stand it by the torso, not by the middle of a picture that also holds a weapon.
    top, tall = int(ys.min()), float(ys.max() - ys.min() + 1)
    band = np.nonzero(mask[top + int(tall * 0.30): top + int(tall * 0.52)].any(0))[0]
    torso = (band.min() + band.max()) / 2.0
    stage = Image.new("RGB", STAGE_SIZE, backdrop)
    left = round(STAGE_SIZE[0] * place - (torso - box[0]) * scale)
    upper = round(STAGE_SIZE[1] * FLOOR_SHARE - (int(ys.max()) + 1 - box[1]) * scale)
    stage.paste(figure, (left, upper), cover)
    out.parent.mkdir(parents=True, exist_ok=True)
    stage.save(out)
    return out


# ---------------------------------------------------------------- clips

class Purse:
    """Keeps clips filmed side by side from spending past the budget together."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pending = Decimal("0")

    @staticmethod
    def spent() -> Decimal:
        return sum((Decimal(str(entry.get("estimated_cost_usd") or 0))
                    for entry in fal_client.read_ledger().get("entries", [])), Decimal("0"))

    def take(self, cost: Decimal) -> bool:
        with self.lock:
            if self.spent() + self.pending + cost > fal_client.budget_limit():
                return False
            self.pending += cost
            return True

    def give_back(self, cost: Decimal) -> None:
        with self.lock:
            self.pending -= cost


def clip_problems(job: dict, path: Path, ffmpeg: str) -> list[str]:
    """What is wrong with a filmed clip, including actions that cannot be cut from it."""
    try:
        clip = tracer.Clip(path, ffmpeg, static=not job["moving"],
                           gun=any(cut.get("muzzle") for cut in job["actions"].values()))
    except tracer.ClipError as exc:
        return [str(exc)]
    found = clip.problems()
    for action, cut in job["actions"].items():
        if cut.get("optional"):
            continue
        try:
            row = tracer.cut_action(clip, cut)
        except tracer.ClipError as exc:
            found.append(f"{action}: {exc}")
            continue
        if "stride_px" in row:
            if row.get("stride_estimated") or row.get("pace_corrected"):
                found.append(f"{action}: clip has no reliable natural foot-strike timing and ground speed")
            speed = row["stride_px"] * row["fps"]       # sprite pixels a second; the body is 75 px tall
            low, high = (55, 190) if cut.get("gait") == "run" else (22, 85)
            if not low <= speed <= high:
                found.append(f"{action}: ground speed {speed:.0f} px/s is not a {cut.get('gait')}")
    return found


def pose_picture(job: dict, folder: Path, tag: str) -> list[str]:
    """Draw a held pose as one picture, from the clip's first frame. Returns what is wrong with
    it: nothing when the picture is kept, otherwise why the pose has to be filmed after all."""
    # Drawn from the armed reference picture, where the figure fills the frame (the edit model
    # changes a large figure's pose and leaves a small one as it is), set on a wider canvas so a
    # levelled gun has room in front of it.
    reference = Image.open(folder / job["reference"]).convert("RGB")
    backdrop = tuple(int(round(value)) for value in tracer.backdrop_of(np.asarray(reference).astype(np.float32)))
    wide = Image.new("RGB", (reference.width + 256, reference.height), backdrop)
    wide.paste(reference, (0, 0))
    start = folder / "start" / (job["file"][:-4] + ".pose.png")
    start.parent.mkdir(parents=True, exist_ok=True)
    wide.save(start)
    out = folder / job["picture"]
    cut = next(iter(job["actions"].values()))
    wrong: list[str] = []
    for attempt in range(2):
        try:
            fal_client.klein_edit(job["pose"], [_data_uri(start)], size=wide.size, seed=7900 + attempt, out=out,
                                  tag=f"{tag}-{job['picture'][:-4]}")
            tracer.still_row(start, out, cut)
            return []
        except (tracer.ClipError, fal_client.FalClientError) as exc:
            wrong = [str(exc)]
    out.unlink(missing_ok=True)
    return wrong


_PRICES: dict[str, Decimal] = {}


def clip_price(take: dict) -> Decimal:
    """What one clip costs with a take's model, asked of fal once per model."""
    if take["model"] not in _PRICES:
        _PRICES[take["model"]] = fal_video.price_per_second(take["model"])
    return _PRICES[take["model"]] * take["seconds"]


def takes_for(tier: str) -> list[dict]:
    """The takes a clip may get, in order: (model, seconds, options). The first with the casting's
    tier, the second with the same model steered differently, the third (only filmed for a clip
    the character cannot do without) with the next model up when there is one."""
    names = list(VIDEO_TIERS)
    tier = tier if tier in VIDEO_TIERS else DEFAULT_TIER
    first = VIDEO_TIERS[tier]
    chosen = [first, {**first, "options": {**first["options"], **first["again"]}}]
    chosen += [VIDEO_TIERS[name] for name in names[names.index(tier) + 1:][:1]]
    plan = []
    for take in chosen:
        options = dict(take["options"])
        if "negative_prompt" in options:
            options["negative_prompt"] = AVOID
        plan.append({"model": take["model"], "seconds": take["seconds"], "options": options})
    return plan


def film(job: dict, folder: Path, price: Decimal, purse: Purse, ffmpeg: str, tag: str,
         tier: str = DEFAULT_TIER) -> dict:
    """Film one clip, look it over, and film it once more if it is bad. Returns the job's report."""
    start = stage_picture(folder / job["reference"], job["place"], folder / "start" / (job["file"][:-4] + ".png"))
    out = folder / job["file"]
    report = {"file": job["file"], "problems": [], "tries": 0}
    if job.get("picture"):
        wrong = pose_picture(job, folder, tag)
        if not wrong:
            return {**report, "picture": job["picture"], "tries": 1, "model": fal_client.EDIT_MODEL}
        print(f"{job['picture']}: {'; '.join(wrong)}; filming the pose instead", flush=True)
    takes = takes_for(tier)
    for attempt, take_with in enumerate(takes if job.get("essential") else takes[:2]):
        price = clip_price(take_with)
        if not purse.take(price):
            report["problems"] = report["problems"] or ["budget reached before this clip"]
            break
        try:
            take = folder / "takes" / f"{job['file'][:-4]}.{attempt}.mp4"
            fal_video.image_to_video(take_with["model"], job["prompt"], start, seconds=take_with["seconds"], out=take,
                                     tag=f"{tag}-{job['file'][:-4]}", options=take_with["options"])
        except fal_client.FalClientError as exc:
            report["problems"] = [f"video model: {exc}"]
            continue
        finally:
            purse.give_back(price)
        report["tries"] = attempt + 1
        report["model"] = take_with["model"]
        report["problems"] = clip_problems(job, take, ffmpeg)
        if not report["problems"] or attempt == 0 or not out.is_file():
            out.write_bytes(take.read_bytes())
        if not report["problems"]:
            break
        print(f"{job['file']} take {attempt + 1}: {'; '.join(report['problems'])}", flush=True)
    return report


# ---------------------------------------------------------------- the whole character

def register(casting: dict) -> None:
    """List the character in its world's theme so stories of that world may cast it."""
    world = (casting.get("meta") or {}).get("world")
    theme = ROOT / "themes" / str(world) / "theme.json"
    if not world or not theme.is_file():
        return
    document = json.loads(theme.read_text(encoding="utf-8"))
    cast = document.setdefault("characters", [])
    if casting["char_id"] not in cast:
        cast.append(casting["char_id"])
        theme.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make(casting_path: Path, *, plan_only: bool = False, pictures_only: bool = False, film_only: bool = False,
         review: Path | None = None) -> dict:
    casting = json.loads(casting_path.read_text(encoding="utf-8"))
    char_id = casting["char_id"]
    folder = tracer.CACHE / char_id
    folder.mkdir(parents=True, exist_ok=True)
    jobs = wanted_clips(casting)
    tier = str(casting.get("video") or os.environ.get("PIXEL_VIDEO_TIER") or DEFAULT_TIER)
    first_take = takes_for(tier)[0]
    price = clip_price(first_take)
    def made(job: dict) -> bool:
        """The job's clip exists, or the picture that stands in for it."""
        return (folder / job["file"]).is_file() or bool(job.get("picture") and (folder / job["picture"]).is_file())

    ffmpeg = tracer.find_ffmpeg()
    reports_file = folder / "report.json"
    reports = json.loads(reports_file.read_text(encoding="utf-8")) if reports_file.is_file() else {}

    def note(report: dict) -> None:
        # Written after every clip: a run that is cut short keeps what it has already checked.
        reports[report["file"]] = {"checks": CHECKS, **report}
        reports_file.write_text(json.dumps(reports, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    for job in jobs if not plan_only else []:
        earlier = reports.get(job["file"])
        if earlier and int(earlier.get("checks", 1)) < CHECKS and (folder / job["file"]).is_file():
            problems = clip_problems(job, folder / job["file"], ffmpeg)
            note({**earlier, "problems": problems, "checks": CHECKS, "again": bool(problems)})
            if problems:
                print(f"{job['file']} no longer passes: {'; '.join(problems)}; filming it again", flush=True)
    todo = [job for job in jobs if not made(job) or reports.get(job["file"], {}).get("again")]
    print(f"{char_id}: {len(jobs)} clips, {len(todo)} still to film, about ${price * len(todo):.2f} "
          f"(${price:.2f} each); ledger ${Purse.spent():.2f} of ${fal_client.budget_limit():.2f}", flush=True)
    if plan_only:
        for job in jobs:
            state = "have" if made(job) else ("draw" if job.get("picture") else "film")
            print(f"  {state}  {job['file']:34s} -> {', '.join(job['actions'])}")
        return {"char_id": char_id, "clips": len(jobs), "to_film": len(todo)}

    base, base_note = reference_picture(casting, folder)
    notes = {"look": LOOK.strip(), "character": casting["appearance"], "reference": base_note,
             "video_model": f"{first_take['model']}, {first_take['seconds']} s per action", "weapons": {}}
    for loadout in casting.get("loadouts", []):
        _, notes["weapons"][loadout["prop"]] = armed_picture(casting, loadout, base, folder)
    if pictures_only:
        for job in jobs:
            stage_picture(folder / job["reference"], job["place"], folder / "start" / (job["file"][:-4] + ".png"))
        print(json.dumps({"char_id": char_id, "pictures": str(folder), "ledger_usd": float(Purse.spent())}))
        return {"char_id": char_id}

    purse = Purse()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for report in pool.map(lambda job: film(job, folder, price, purse, ffmpeg, f"character-{char_id}", tier), todo):
            note(report)
    for job in jobs:
        # A clip left by an earlier run that never got to check it is checked now.
        if (folder / job["file"]).is_file() and job["file"] not in reports:
            note({"file": job["file"], "problems": clip_problems(job, folder / job["file"], ffmpeg), "tries": 0})

    good = {job["file"] for job in jobs if made(job) and not reports.get(job["file"], {}).get("problems")}
    pictures = {job["file"] for job in jobs if job["file"] in good and not (folder / job["file"]).is_file()}
    bad = {name: report["problems"] for name, report in reports.items() if report.get("problems")}
    if film_only:
        result = {"char_id": char_id, "clips_good": sorted(good), "clips_rejected": bad,
                  "ledger_usd": float(Purse.spent())}
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return result
    spec = {"char_id": char_id, "meta": casting.get("meta", {}), "colours": int(casting.get("colours", 32)),
            "reference": notes, "sheets": sheet_spec(casting, jobs, good, pictures)}
    if not casting.get("unarmed", True) and casting.get("loadouts"):
        spec["always_holds"] = casting["loadouts"][0]["prop"]
    if not spec["sheets"]["base"].get("idle"):
        raise SystemExit(f"{char_id}: no usable standing clip, so no character. Problems: {bad}")
    if not spec["sheets"]["base"].get("walk"):
        raise SystemExit(f"{char_id}: no usable grounded walking cycle. Problems: {bad}")
    spec_path = TRACED / f"{char_id}.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tracer.build(spec_path, review)
    register(casting)
    result = {"char_id": char_id, "clips_used": sorted(good), "clips_rejected": bad,
              "ledger_usd": float(Purse.spent())}
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("casting", type=Path)
    parser.add_argument("--plan", action="store_true", help="list the clips and the price, spend nothing")
    parser.add_argument("--pictures", action="store_true", help="stop after the reference pictures")
    parser.add_argument("--film-only", action="store_true",
                        help="film and check the clips but leave the spec and the sprite sheets alone")
    parser.add_argument("--budget", help="most the fal ledger may reach in total, in USD")
    parser.add_argument("--review", type=Path, help="write the finished sheets to this picture")
    args = parser.parse_args()
    if args.budget:
        os.environ["PIXEL_FAL_BUDGET_USD"] = args.budget
    make(args.casting, plan_only=args.plan, pictures_only=args.pictures, film_only=args.film_only,
         review=args.review)


if __name__ == "__main__":
    main()
