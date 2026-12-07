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

## What can still be saved

| Lever | Saving | State |
| --- | --- | --- |
| Draw held poses with an image edit instead of a clip. In the current kits only the rifle `kneel` clip is nothing but a held pose. | $0.28 on a rifle character: 20% of a support (1 clip of 5); under 10% of a lead, estimated, as the script has not made a rifle lead yet; none on a blade character | Not built. A still picture has no reference frame to scale and place it by, so the tracer needs a second way to align it. |
| Leave out actions a story does not use (`skip` and `grade` in the casting file). | One clip, $0.28, per action left out | Works today |
| A cheaper video model. LTX ($0.02 a second, $0.10 a clip) failed both trials: the backdrop changed colour in the walk and the body broke apart in the fall. Hailuo 02 ($0.045 a second) and Wan 2.5 ($0.05) list 10% to 20% below Kling ($0.056). | None from LTX; up to 20% from the other two if their clips pass the check | LTX tested and rejected; Hailuo and Wan not tried |

Not tried: pose-guided image generation, where each frame is drawn to a skeleton taken from a
clip that already exists, so one character's walk could be redrawn for the next. Its price was
not looked up, and every frame is still drawn on its own, which is where the test above failed.
