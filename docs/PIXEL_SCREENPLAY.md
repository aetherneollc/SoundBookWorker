# Pixel screenplays

A pixel film is made from a **screenplay**: a JSON file that says who is in the story, where each
sequence plays, and beat by beat what happens and what is said over it. A screenplay never gives
a pixel position, a frame count, a camera or a sound. `godot_pixel/screenplay.py` (the director)
decides all of those, the same way for every story, and renders the film.

```bash
cd godot_pixel
python screenplay.py screenplays/apocalypse_ch1.json                 # voices with local MOSS, renders
python screenplay.py screenplays/ming_ch1.json --voice none --no-render   # stage.json only, no audio
python screenplay.py screenplays/apocalypse_ch1.json --only 5-9      # just those shots, as a clip
```

Output goes to `godot_pixel/output/screenplays/<name>/`: `stage.json`, the `pixel_library` it
needs, `voice/` and `<name>.mp4`.

From the control plane the same screenplay travels in a render manifest:
`{"renderer": "godot_pixel", "pixel_stage_version": 3, "screenplay": {...}, "tts_engine": "moss",
"audio_tracks": [{"tts_text": <line>, "caption_text": <line>, "tts_voice": ...}, ...]}`.
The workflow synthesizes `audio_tracks` as for every other renderer; the director matches each
screenplay line to its track by text and cuts every shot to the length of what is said over it.

## The file

```json
{
  "screenplay_version": 1,
  "title": "末日生存 · 荒原突围",
  "subtitle": "旧纪元第 412 天 · 废土公路",
  "end_card": {"title": "荒原突围", "text": "第一章完"},
  "theme": "apocalypse",
  "language": "zh",
  "narrator_voice": "Weiguo",
  "cast": {
    "hero":   {"char": "apoc_survivor_v3", "name": "幸存者", "weapon": "assault_rifle", "vehicle": "wasteland_suv_side"},
    "raider": {"char": "apoc_raider_v3", "name": "掠夺者", "weapon": "assault_rifle", "voice": "Weiguo"}
  },
  "sequences": [ ... ]
}
```

- `theme` is a folder under `godot_pixel/themes/`; it supplies music, ambience and the era check.
- `cast`: `char` is a character in `library/characters/`. `weapon` (or `weapons`, a list) are prop
  ids; a gun is anything named rifle, gun, pistol or musket, everything else is a blade.
  `vehicle` is the car the role drives. `voice` is the TTS voice of the role's spoken lines.
- The title card is put on the first shot and the end card on the last; a credits shot follows.

## Sequences

| `type` | What it is | Fields |
| --- | --- | --- |
| `vista` | A slow pan over the map of the world. | `map` (an `iso_*` scene), `time` (`"night"` grades it dark), `weather` (`rain`, `dust`, `snow`), `sound`, `text` |
| `scene` | Things happening in one place. | `place` (a scene id), `time` (overrides the place's own `time_of_day`), `beats` |
| `drive` | Shots from the road. | `beats`, each with a `view` and `text` |

Drive views: `cockpit` (through the windscreen), `mirror` (a pursuer appears in the mirror),
`brake` (the driver brakes, the pursuer shoots past), `road` (landmarks go by), `pursuer` and
`pursuer_again` (from behind the chasing motorcycle), `saddle` (the rider's own view).

A new `scene` sequence starts with an empty place: bring people in with `arrive`, `enter` or
`present`.

## Beats of a scene

Every beat may carry `text` (narration; a string, or a list with one line per shot the beat
makes) or, for `say`, a `line`. `meanwhile` says what others do during the beat:
`"meanwhile": {"hero": "cover"}`. `mood` is `quiet`, `tense`, `threat` or `aftermath`.
`offscreen: {"sound": "rifle_burst.wav", "at": 0.4}` adds a sound from outside the frame.

| `do` | Fields | What happens |
| --- | --- | --- |
| `arrive` | `who`, `at` (landmark, optional) | The role's car rolls in from the right and stops; the driver gets out. |
| `leave` | `who` | The driver walks to the door, gets in, and the car pulls away. Two shots. |
| `present` | `who`, `at`, `facing`, `armed`, `aiming` | The role is already standing there when the sequence opens. No screen time. |
| `enter` | `who`, `from` (`left`/`right`), `toward` + `apart`, or `to`; `armed`, `aiming`, `pace` | The role walks in from the edge of the frame and stops. `toward` stops at gun range (or blade range) from that person. |
| `walk` | `who`, `to` or `by`, `then`, `pace`, `short` | Walk to a landmark, `car_door`, `cover` (behind the car), another role, a share of the street (`0.68`) or `by` so many pixels; then optionally an activity. |
| `say` | `who`, `line`, `wide` | The role speaks. A tight two-shot when the listener is near. |
| `hold` | `close`, `wide` | Nobody moves. With `mood: aftermath` weapons come down. |
| `closeup` | `plate`, `sound` | A full-screen picture from `library/closeups/`. |
| `shoot` | `who`, `at` (a role or a thing), `result` (`miss`, `dodge`, `hit`, `kill`), `shots`, `kills` | Gunfire. Shooting a thing (a barrel) blows it up and kills the roles in `kills`. |
| `strike` | `who`, `at`, `result` (`parry`, `dodge`, `hit`, `kill`) | A blow with a blade: the attacker closes to reach and cuts. |
| `place` | `thing`, `asset`, `at` or `near` | A prop stands in the street from now on. No screen time. |
| anything else | `who` | An activity where the role stands: `look`, `search`, `pickup`, `use`, `refuel`, `kneel`, `draw`, `draw_gun`, `draw_blade`, `holster`, `aim`, `cover`, `stand`, `turn`, `reel`, `wait`. |

Places are named, never measured: `to` and `at` take a landmark of the scene (see `landmarks` in
its `scene.json`), `car_door`, `cover`, another role, a placed thing, or a share of the street's
width between 0 and 1.

## What the director decides

- **Staging.** People stand where the place and the others put them: beside the car door, behind
  the car's tail for cover, at gun range (170 px) or blade range (96 px) from an opponent, 44 px
  apart when a blade lands. Positions carry over from shot to shot; nobody jumps.
- **Timing.** An action lasts exactly as long as its animation in the character's sprite sheet.
  A shot lasts as long as its action and the line spoken over it. A map shot whose line runs past
  eight seconds becomes two pans.
- **Framing.** Wide when people are apart, a pan when someone walks far, tight (2x) when two
  people are within 96 px or a moment belongs to one of them.
- **Light.** Headlamps are on only where the place's `time_of_day` is `night`. A vista with
  `time: night` is graded dark.
- **Fights.** Everything hangs on the frame a shot or a blow lands on: the flash, the sparks, the
  sound and the other person's reaction. Once a fight has started, a volley that hits nobody
  opens tight on the shooter before the street is shown, and the one shot that decides it stays
  on the shooter until the flash and cuts to the street on what it does.
- **Hands.** A weapon in hand is drawn by the character's armed sheet. Someone who has to pick
  something up puts the weapon away first; someone pointing a gun does not lower it to gesture.
- **Sound.** Every landed frame has its sound, and the heavy ones (a hit, a kill, a blast) get a
  low boom under them (`asset_pipeline/gen_impact_sfx.py`).

A screenplay that asks for something the place does not have (an unknown landmark, a person who
has not entered, a weapon the role does not carry) is refused with a message that names it.
Three shots of the same kind in a row (three close-ups, three windscreen views) are refused too.

## New characters

A character is made once and kept as sprite sheets; the video model is never needed again for it.

```bash
cd godot_pixel
python asset_pipeline/make_character.py asset_pipeline/casting/<char_id>.json --plan        # clips and price, spends nothing
python asset_pipeline/make_character.py asset_pipeline/casting/<char_id>.json --pictures    # reference pictures only (cents)
python asset_pipeline/make_character.py asset_pipeline/casting/<char_id>.json --budget 20   # everything; 20 USD is the most the ledger may reach
```

The casting file describes the person in words (`appearance`), the weapons carried (`loadouts`:
`prop`, `kind` rifle or blade, `weapon` in words) and whether they are a `lead` or `support`.
The script draws a side-view reference, edits it once per weapon, films each action of the kit
(5 s each, on a wide flat stage), checks every clip and films a bad one once more, finds the
frames of each action from the motion, and writes `library/characters/<char_id>/`. Costs are
recorded in `asset_pipeline/ledger.json`; everything paid for is cached, so a second run is free.

A character who drives needs the car built with them at the wheel:
`python asset_pipeline/gen_wasteland_suv_side.py --driver <char_id>`.
