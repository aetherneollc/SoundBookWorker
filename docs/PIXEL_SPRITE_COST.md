# What a pixel character costs: video clips or generated pictures

Question: is it cheaper to draw a character's sprite frames with an image model than to trace
them from generated video? Measured on 2026-12-08 with the models the pipeline uses
(fal.ai: FLUX.2 Klein for pictures, Kling v2.1 standard for video). Numbers are from
`godot_pixel/asset_pipeline/ledger.json` and the four characters in the library.

## Short answer

- **Anything that moves** (walk, run, slash, hit, fall, pick up, talk): trace it from video.
  The image model could not draw a motion on request, so its lower price per frame buys nothing.
- **A held pose** (a kneeling aim) and **close-ups**: an image edit does it first time for about
  a third of a cent, where a clip costs 28 cents.
- A character is paid for once. After that every film reads the sprite sheets; no model is called.

## Prices

| | Image edit (512x640) | Video clip (5 s) |
| --- | --- | --- |
| Price | $0.0033 per picture | $0.28 per clip |
| Frames delivered | 1 | 60 to 120 |
| Per frame delivered | $0.0033 | $0.002 to $0.005 |
| Per frame that ends up in a sheet | $0.0033 | $0.011 to $0.013 (25 to 29 cells are kept from a clip) |

What the four characters cost in video, with everything the automatic check sent back for a
second take included:

| Character | Actions | Clips paid | Sprite cells | Video cost | Per cell |
| --- | --- | --- | --- | --- | --- |
| `apoc_raider_v3` (support, rifle) | 9 | 5 | 132 | $1.40 | $0.011 |
| `qing_bannerman_v3` (support, sabre and musket) | 11 | 8 (1 retake) | 172 | $2.24 | $0.013 |
| `ming_soldier_v3` (lead, sabre) | 17 | 14 (1 retake) | 363 | $3.92 | $0.011 |
| `apoc_survivor_v3` (lead, rifle; made by hand first) | 14 | 16 (11 in use, 3 replaced by later takes, 2 failed trials of a cheaper model) | 316 | $4.12 | $0.013 |

On paper, pictures at $0.0033 would make the raider's 132 cells for $0.44 instead of $1.40.

## Why pictures do not replace video

The test (`docs/img/image_vs_video_sprites.jpg`, 2.4 cents):

- **Four walk poses, one edit each**, each prompt describing one phase of a stride (contact,
  down, passing, up). The face and clothes held. The poses did not follow the prompts: all four
  came out as much the same mid-stride, none with the legs passing, and the figure's size drifted
  from picture to picture. They do not assemble into a cycle.
- **A whole sprite sheet in one picture** ("eight frames of his walk cycle"). It drew six figures
  in nearly the same pose.
- **One held pose** (kneeling, rifle aimed). Right first time.

A walk cycle needs frames that differ in exactly the right way; a clip gives them because they
are one motion. Of the 25 clips filmed for the three characters made by `make_character.py`, 23
passed the automatic check on the first take and the other two on the second.

## A cheaper video model that passes: 512p at a third of the price

Measured on 2026-12-08 after the table above: `fal-ai/minimax/hailuo-02-fast/image-to-video`
(512p, $0.017 a second, 6 s clips, so $0.10 a clip against $0.28). Two clips of an existing
character were filmed with it, a walk and a sabre cut ($0.20): both passed every automatic check
on the first take, and the art style and flat backdrop held. 512p is still four and a half times
the height of the 75-pixel sprite the clip is traced into.

`make_character.py` now films a first take with this model (`video: economy`, the default) and
only a take that fails the checks again with Kling. Two clips are a small sample; the retake is
what keeps a bad cheap take from costing a character.

| | Kling v2.1 standard | Hailuo 02 Fast (first take) |
| --- | --- | --- |
| Supporting character, rifle (5 clips) | $1.40 | $0.51 |
| Lead, sabre (13 clips) | $3.64 | $1.33 |

A character made for one story is filmed doing only what that story has it do (`needs`), which
takes further clips off these counts.

### What the first characters made by the render workflow showed

The first film ordered through the panel (2026-12-08) had the workflow make two swordsmen. The
supporting one needed seven clips: three passed on the cheap first take, four were retaken with
Kling ($0.71 + $1.12 = $1.83), and two of those were still refused. Looking at why:

- **The walk was fine.** The check could not follow a planted foot (black trousers, legs crossing
  each other), measured a ground speed of zero and refused both takes. A gait whose step is
  steady but whose feet cannot be followed is now given the usual speed of that gait.
- **The hit, the parry and the fall had strangers in them.** Asked for someone "struck by a blow
  from the right", both models painted the blow: a spear, another man's blade, a burst of light.
  The checks let two of these through and they were traced into the sprite. The same was found
  in two characters of the library made earlier with Kling.

The clips now ask for the reaction alone ("flinches as if something had hit his shoulder ... he
is the only thing in the picture"), and a clip with light or colours that are not the actor's
own is refused. With that wording six clips were filmed with the cheap model (three of the new
character, three to replace the bad ones of the library): all six passed on the first take, at
$0.10 each.

So the order of takes changed: the cheap model, the cheap model again steered differently, and
Kling only as a third take for a clip the character cannot do without. A clip that passes on a
cheap take costs $0.10; one that needs all three costs $0.48.

## What can still be saved

| Lever | Saving | State |
| --- | --- | --- |
| Draw held poses with an image edit instead of a clip. In the current kits only the rifle `kneel` clip is nothing but a held pose. | $0.09 on a rifle character at economy prices (a picture is $0.011, the clip $0.10); none on a blade character | In use: the picture is tried first and the pose is filmed only if it fails its checks. One trial, on the raider: drawn from the wide stage picture the model left the pose unchanged twice; drawn from the reference picture, where the figure fills the frame, it came out right the first time. The pose is stood on the standing figure's floor line and checked for size by the width of the head. |
| Leave out actions a story does not use. `needs` in the casting lists the actions it does use; `renderer/pixel_cast.py` fills it in from the screenplay when a film brings a new character. | One clip per action left out | In use |
| A cheaper video model. LTX ($0.02 a second) failed both trials: the backdrop changed colour in the walk and the body broke apart in the fall. Hailuo 02 Fast ($0.017 a second, 512p) passed both of its trials. | 64% of every clip that passes on the first take | In use: the `economy` tier, with Kling for retakes |

Not tried: pose-guided image generation, where each frame is drawn to a skeleton taken from a
clip that already exists, so one character's walk could be redrawn for the next. Its price was
not looked up, and every frame is still drawn on its own, which is where the test above failed.
