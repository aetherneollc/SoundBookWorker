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
  `gun` says what kind of gun his gun is fought as when that is not what its name says
  (`"gun": "sniper"`; the kinds are in `weapons.json`): the sheet draws one long gun, the kind
  decides how far it carries and how its shot is shown.
- For the whole film: `"gore": false` lets nobody be cut apart (a `behead`, `sever` or `cleave`
  is played as a `kill`); `"fight"` (1 to 2) multiplies the rounds of every `duel`; `"music"`
  and `"music_level"` are under Music below. The panel sets these from its settings page.
- The title card is put on the first shot and the end card on the last; a credits shot follows.

## Sequences

| `type` | What it is | Fields |
| --- | --- | --- |
| `vista` | A slow pan over the map of the world. | `map` (an `iso_*` scene), `time` (`"night"` grades it dark), `weather` (`rain`, `dust`, `snow`), `sound`, `text` |
| `scene` | Things happening in one place. | `place` (a scene id), `time` (overrides the place's own `time_of_day`), `beats` |
| `drive` | Shots from the road. | `beats`, each with a `view` and `text` |

Drive views: `cockpit` (through the windscreen), `mirror` (a pursuer appears in the mirror),
`brake` (the driver brakes, the pursuer shoots past), `road` (landmarks go by), `pursuer` and
`pursuer_again` (from behind the chasing motorcycle), `saddle` (the rider's own view). The
pursuer rides one machine: the bike seen from behind, the one whose bars the saddle view looks
over and the one that passes the car are the same sport bike. The road is empty, so nobody
changes lane or shows an indicator; the road's own landmarks (a sign bridge, an overpass, a
tunnel mouth) go by where they stand on it.

A new `scene` sequence starts with an empty place: bring people in with `arrive`, `enter` or
`present`.

## Beats of a scene

Every beat may carry `text` (narration; a string, or a list with one line per shot the beat
makes) or, for `say`, a `line`. `meanwhile` says what others do during the beat:
`"meanwhile": {"hero": "cover"}`. `mood` is `quiet`, `tense`, `threat`, `urgent` (people run) or
`aftermath`.
`offscreen: {"sound": "rifle_burst.wav", "at": 0.4}` adds a sound from outside the frame.

| `do` | Fields | What happens |
| --- | --- | --- |
| `arrive` | `who`, `at` (landmark, optional) | The role's car rolls in from the right and stops; the driver gets out. |
| `leave` | `who` | The driver walks to the door, gets in, and the car pulls away. Two shots. |
| `present` | `who`, `at`, `facing`, `armed`, `aiming`, `parked`, `car_at` | The role is already standing there when the sequence opens. With `parked: true`, his car is already parked beside him (`car_at` landmark, optional) so a cold-open fight has cover and a getaway. No screen time. |
| `enter` | `who`, `from` (`left`/`right`), `toward` + `apart`, or `to`; `armed`, `aiming`, `pace` | The role walks in from the edge of the frame and stops. `toward` stops where what he carries is used from: a gun at its kind's range (`weapons.json`), a blade a few paces off. `apart` overrides it and is rarely needed. |
| `walk` | `who`, `to` or `by`, `then`, `pace`, `short` | Walk to a landmark, `car_door`, `cover` (behind the car), another role, a share of the street (`0.68`) or `by` so many pixels; then optionally an activity. |
| `say` | `who`, `line`, `wide` | The role speaks. A tight two-shot when the listener is near. |
| `hold` | `close`, `wide` | Nobody moves. With `mood: aftermath` weapons come down. |
| `closeup` | `plate`, `sound` | A full-screen picture from `library/closeups/`. |
| `shoot` | `who`, `at` (a role or a thing), `result` (`miss`, `dodge`, `hit`, `kill`), `shots`, `kills`, `where`, `reaction`, `scope` | Gunfire. Shooting a thing (a barrel) blows it up and kills the roles in `kills`. `where` is the part of the body a hit lands on (`arm`, `shoulder`, `chest`, `belly`, `leg`, `head`). `reaction` is what the other does when it misses: `cover`, `run`, `duck` or `stand`; left out, the director picks. `scope: true` shows the shot at a role through a telescopic sight, with a gun that can carry one (a rifle); a sniper rifle is always shown so unless the beat says `scope: false`. |
| `strike` | `who`, `at`, `result` (`parry`, `dodge`, `hit`, `kill`, `behead`, `sever`, `cleave`), `where` | One blow with a blade: the attacker closes to reach and cuts. |
| `duel` | `who`, `with`, `rounds`, `result` (`break`, `hit`, `kill`, `behead`, `sever`, `cleave`), `winner`, `pass`, `where`, `wide` | Blades at length: the two trade `rounds` cuts (parried, slipped, answered with a riposte, locked blade on blade) and it ends as `result` says. `winner` lands the last one (default `who`). `pass: true` makes it a cut delivered at a run, past the other man. |
| `place` | `thing`, `asset`, `at` or `near`, `state` | A prop stands in the street from now on, in the `state` given. A fixture (a prop whose `prop.json` says `"stands": "back"`, like the bar of a gate) is put at the foot of what stands behind the street, exactly at the landmark `at` names. No screen time. |
| anything else | `who`, `at`, `thing`, `state`, `then`, `leaves`, `short` | An activity: `look`, `search`, `pickup`, `use`, `refuel`, `kneel`, `draw`, `draw_gun`, `draw_blade`, `holster`, `aim`, `cover`, `stand`, `turn`, `reel`, `wait`. Where the role stands, or `at` a place, in which case he goes there first. With `thing` it is done to that placed thing, and `state` is how the thing is left: it changes when his hands are on it. `then` is a second activity straight after, `leaves` the thing's state after that one. |

What the words say is done somewhere must be done there. "He picks up the broken bar and sets it
back across the gate" is a bar placed at the gate and a beat at it:

```json
{"do": "place", "thing": "bar", "asset": "ming_gate_bar", "at": "city_gate", "state": "fallen"},
{"do": "pickup", "who": "hero", "thing": "bar", "state": "taken", "then": "use", "leaves": "default"}
```

He walks to the gate (to the far lane, right in front of it: a thing at the foot of the wall is
reached from there), stoops, the bar is gone from the ground, and as he works at the doors it
is across them, where it stays for the rest of the film.

Places are named, never measured: `to` and `at` take a landmark of the scene (see `landmarks` in
its `scene.json`), `car_door`, `cover`, another role, a placed thing, or a share of the street's
width between 0 and 1.

## What the director decides

- **Staging.** People stand where the place and the others put them: beside the car door, behind
  the car's tail for cover, and at the distance their weapon is used from. Positions carry over
  from shot to shot; nobody jumps.
- **Weapons.** `godot_pixel/weapons.json` says how each kind of weapon is fought with: for a
  gun the nearest, usual and furthest distance it is fired from (a pistol 40/130/200 px, a
  shotgun 30/90/150, a submachine gun 50/150/240, a bow 60/180/300, a musket 60/200/340, a
  rifle 70/220/500, a sniper rifle 150/250/640; a wide shot shows 320), how hard it kicks the
  picture and how far it knocks back a man it hits or kills; for a blade its reach and how far
  it knocks. A prop is given a kind by its name (`assault_rifle` is a rifle, `ming_saber` a
  sword) or names one in its own `prop.json` under `weapon`; the cast may give a role's gun
  another kind (`gun`). Someone who threatens with a gun stops at its usual distance; someone
  further off than it carries walks up before he fires, and someone within what it carries
  fires from where he stands, however far that is. A blade lands from
  where the character's own sheet has its tip on the frame of the cut (`reach_px`, measured when
  the sheet is traced), so a long lunge lands from further off than a short chop, and a cut
  that is going to be blocked is thrown from a little further still, so the blades meet between
  the two instead of the two men standing in each other.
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
- **Long shots.** A gun that carries further than a frame is wide is fired from there: the two
  are never in one picture, so the shooting is cut between the man who fires (close on him) and
  the place his rounds land, where the other man is hit, runs or drops.
- **Through the sight.** A sniper rifle's shot, and a rifle's when the beat asks (`scope`), is
  seen through the sight: first the shooter, close, bringing the rifle up; then the target in
  the round picture of the scope, everything outside it black, the cross-hairs drifting and
  settling on him, the kick of the shot, and what the round does seen through the glass before
  the film goes back to the street. A musket, a bow or a pistol has no sight to look through.
- **Under fire.** Nobody stands in the open waiting for the next shot. The first one that misses
  sends its target at a run behind the parked car, where he stays low and is drawn half behind
  it; with no car he runs off if he is unarmed, and otherwise drops to a knee, jumps back or
  gives ground. Someone who fires from cover goes back to it. When a person walks in with a
  weapon up, the others turn to face it, and whoever has a weapon pointed at him runs rather
  than walks.
- **Wounds.** A hit is blood on the frame it lands and a wound from then on: it shows on the
  body in every later shot and place, he walks slower (slower still when it is a leg) and never
  runs, and a bullet puts him on a knee. A kill leaves a pool that is still on the ground in
  the shots that follow. `behead`, `sever` (the sword arm) and `cleave` (at the waist) cut the
  body apart where it stands: what is cut off flies clear and the rest falls as one piece. It
  needs no art of its own, so it works for every character.
- **Impact.** A blow that lands is felt, not only shown. On its frame every figure is held
  still for a few frames (a real hold: the action carries on afterwards from where it stopped),
  the camera is knocked the way the blow travels and settles, a burst is thrown from the point
  of contact, the struck figure goes white and then red, and he is driven back across the
  ground with dust at his heels. A blocked cut gets a short hold, steel-coloured sparks and a
  flash of light, and still shoves the man who blocked it back. The blow that ends a fight gets
  the longest hold, two or three frames of black-and-white impact frame with the camera brought
  in on it, and throws the body off its feet before it falls. A gunshot kicks the camera back,
  throws light over the street for a frame and draws the line of the bullet; an explosion does
  all of it at once and throws whoever stood beside it. How hard each kind of blow lands is
  the `IMPACT` table in `screenplay.py`.
- **Duels.** A `duel` is shown whole, from far enough back to hold everywhere the two go, in
  shots of about four seconds with the last blow in a shot of its own. It is fought in runs of
  quick cuts: of each cut only the frames around the one it lands on are played, so blade meets
  blade about three times a second, the attacker coming on a step with every cut and the other
  man giving ground, each meeting with its sparks, its knock of the camera and its instant of
  held picture, the last of a run harder. A round of the screenplay is one phrase, dealt in
  turn from eleven so that no two rounds running look alike: a run of cuts that are parried; a
  leap (he springs and comes down on the other's guard with the whole cut); a run answered by
  a run that drives the fight back the way it came; a swap (they run past each other, blades
  meeting as they cross, and turn); a longer flurry; a bind (the last cut is not drawn back:
  the two stand blade on blade, straining, until one is thrown off); a sweep at the legs that
  the other jumps and answers; a rebound (both cut at once and are thrown apart); a lunge held
  at full stretch that is slipped and answered; a shove (a cut, then the shoulder: the other is
  driven back off balance and cut at before he has his feet); and a spring back out of a full
  cut and straight in again. Every one of them keeps the rules above: a cut is thrown from
  where the blade reaches, and nobody passes through anybody except where the move is to go
  past. The blow that settles it
  comes at the end of a combination. Nobody stands waiting for the narrator: when the words
  over a shot run longer than what was staged, the blades go on meeting until they end.
- **Cars.** A side-view car's driving frames are one full turn of its wheels, and the frame
  shown is how far the car has rolled (`roll_px` in the state: the ground one frame of the turn
  covers), so the tyres hold the road while it pulls away and as it stops; above a speed the
  blurred set of the state is shown (`fast`), a wheel that turns too far between two pictures
  to be drawn sharp. Only what goes round is turned (tread, rim, bolts); the shadow of the arch
  stays on the tyre where it falls. The driver climbs in: front foot up on the step, head
  ducked, hips across to the seat, the other leg drawn in, the door pulled shut; a traced
  character does it with his own upper body and legs drawn to match.
- **Rendering.** A render window that is minimised draws nothing while the movie writer goes on
  saving the last picture; the player notices, puts the window back, and the renderer runs
  those frames again, so a film never stands still for the rest of a shot.
- **Music.** Every world has recorded cues in `library/music/<set>/` (calm, tension, battle,
  chase, aftermath; made once by `asset_pipeline/make_music.py` from the descriptions in
  `asset_pipeline/music/sets.json`). `godot_pixel/music.py` lays them under the whole film by
  what each shot is: a fight plays the battle cue and keeps it through the close-ups and lines
  between two bouts, the road plays the chase, what follows a fight plays the aftermath. Cues
  cross-fade (a fight comes in at once), carry on from where they last stopped, and drop under
  every spoken line. A screenplay may name a set (`"music": "ming"`), set its level
  (`"music_level": 0.8`) or turn it off (`"music": "none"`); a world with no set of its own
  gets the default one.
- **Voices.** The narrator and every member of the cast who speaks get different voices, picked
  by the character's sex (`voice` in the cast names one outright). In the subtitles a spoken
  line carries the speaker's name and a warmer colour than the narration.
- **Hands.** A weapon in hand is drawn by the character's armed sheet. Someone who has to pick
  something up puts the weapon away first; someone pointing a gun does not lower it to gesture.
- **Sound.** Every landed frame has its sound, and the heavy ones (a hit, a kill, a blast) get a
  low boom under them (`asset_pipeline/gen_impact_sfx.py`).
- **What a sheet lacks.** A character made by the render workflow may have come out without an
  action (its clip failed the checks every time). The film is made all the same: with no run he
  hurries his walk; with no walk he takes his run slowly, and with neither he is moved across
  as he stands; with no fall drawn, a kill freezes the pose he is in and lays the body over in
  one piece, the way a body that is cut apart falls; a close-up of a cast member's face that
  was never drawn (`<char>_eyes`) becomes a tight shot of the people, with the same words.

A screenplay that asks for something the place does not have (an unknown landmark, a person who
has not entered, a weapon the role does not carry) is refused with a message that names it.
Three shots of the same kind in a row (three close-ups, three windscreen views) are refused too.

## Where the media is

Pictures, sound, music and fonts are not in git. They are in the media store (Cloudflare R2
with Google Drive behind it, the store the panel keeps everything else in) as one zip pack per
folder of `godot_pixel/library/`, and `godot_pixel/library.lock.json`, which is in git, names
the packs this revision of the code needs and lists every file in them with its hash. The
descriptions (`character.json`, `scene.json`, `prop.json`, `music.json`) stay in git.

```
python godot_pixel/library_store.py pull      # a new clone, or after pulling someone's lock
python godot_pixel/library_store.py status    # what differs here from the lock
python godot_pixel/library_store.py push      # after making or changing media; then commit the lock
```

The store is reached with what the environment has: R2 keys (the render workflow), or the panel
(`SOUNDBOOK_PANEL` with `SBMCP_TOKEN`), which also reads a pack back from Drive when R2 has let
it go. The render workflow pulls before it renders. Characters the panel makes for a story are
stored one by one under `pixel_library/characters/`, as before.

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
(on a wide flat stage), checks every clip and films a bad one again, finds the frames of each
action from the motion, and writes `library/characters/<char_id>/`. Costs are recorded in
`asset_pipeline/ledger.json`; everything paid for is cached, so a second run is free.

The clips ask for the person alone. Asked for someone "struck by a blow", a video model paints
the blow as well: the other man's blade, a spear, a burst of light, and all of it is traced into
the sprite. So a hit, a parry and a fall are described as what the body does ("flinches as if
something had hit his shoulder"), every standing clip says that nothing else is in the picture,
and the checks refuse a clip in which something else turns up: light or colours that are not
the actor's own over a tenth of his body in two frames, a silhouette that more than doubles,
or anything reaching in from the side of the stage. Gunfire is the exception: it is wanted in
the clip, to time the shot by, and the tracer takes it out.

A character who drives needs the car built with them at the wheel:
`python asset_pipeline/gen_wasteland_suv_side.py --driver <char_id>`.

What keeps the price down:

- **`video`** in the casting (or `PIXEL_VIDEO_TIER`): `economy` (the default) films a first take
  at 512p with the cheapest model. A take that fails the checks is filmed again with the same
  model steered differently, and only a clip the character cannot do without (standing, walking,
  fighting with what it carries, being hit, falling) gets a third take with `standard`.
- **`needs`** in the casting: the engine actions the story uses (`screenplay.needs(play, role)`
  lists them). Clips for anything else are not filmed. Without `needs` a `lead` gets every clip.

### Characters a story brings with it

A version 3 manifest may cast someone the renderer's checkout does not have. Before the stage is
prepared, `renderer/pixel_cast.py` completes the cast:

| The cast entry has | What happens |
| --- | --- |
| `char` that is in `library/characters/` | Nothing. |
| `library_key`, or a package in the store under `pixel_library/characters/<char>/library.zip` | The package is downloaded and unpacked. If this screenplay has the character do something no film before did (`needs.json` in its folder lists what it was filmed for), `source.zip` (`source_key`) is downloaded too, only the clips it lacks are filmed from the same reference pictures, and both packages are stored again. |
| `casting` (`appearance` in English, `gender`, `grade`) | The character is made now, with the weapons the entry lists and only the actions the screenplay uses, and a close-up of its face (`closeups/<char>_eyes`, one image edit of its reference picture), then packed and uploaded: `library.zip` (what the player needs) and `source.zip` (description, reference pictures, clips, so actions can be added later). |

The store is the R2 bucket the workflow already uses; the panel copies it to Google Drive and puts
objects back before a render that names them, so `pixel_library/` there is the one place made
characters live. The workflow's callback tells the panel what was made, and the panel casts those
characters again: a story's own people in every later episode, extras in any story.

A film is rendered once per picture format, side by side, and both renders complete the same cast.
The first to write `pixel_library/characters/<char>/making.json` makes the character (and renews
that claim every two minutes while it works); the other waits for the package and downloads it.
A claim that is withdrawn (the making failed) or not renewed for ten minutes (the render died)
lets the waiting render make the character itself.

Making a character needs `FAL_KEY`. The workflow has none of its own: `pixel_cast.py` asks the
panel for it (`/api/worker-keys`, authorised by the callback token) and masks it in the log. A job
may spend at most `PIXEL_FAL_BUDGET_USD` (6 in the workflow).

When a pixel step fails, the end of what it wrote to stderr goes back to the panel as the job's
`error` (`renderer/callback_body.py`), so the reason is on the panel and not only in the
workflow's log.
