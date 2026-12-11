# `apoc_survivor_v3` walk timing repair

This repair uses the existing, named character ID `apoc_survivor_v3`. It changes only the walk playback rate; the atlas art and other actions stay intact.

## Evidence

- `asset_pipeline/traced/apoc_survivor_v3.json` selects `stride.mp4` with gait range `[6, 14]`, but hard-codes the walk rate to 24 fps.
- The cached source clip metadata (`asset_pipeline/.cache/traced/apoc_survivor_v3/stride.mp4.json`) records the prompt as a side-view tracking walk, 5 seconds long. The clip probe finds 61 distinct frames at 12.1 fps, a repeat at frames 31–50, 9.5 frames per step, and a measured step duration of 0.79 seconds.
- The exported atlas is 4,800×1,344 px with 120×96 px cells. Its walk is row 2, frames 0–18 (19 frames), and `character.json` stores `stride_px=2.09`.
- At 24 fps the atlas plays 19 frames in 0.792 seconds: 0.396 seconds per step. That is just faster than the generator's natural walk band of 0.40–0.50 seconds per step. The matching 19 fps playback takes 1.0 second per full two-step cycle, or 0.50 seconds per step.
- Pixel inspection of the 19 walk cells shows the lowest opaque pixel at y=91 or y=92 (1 px total spread). The fixed `foot` anchor is `[56,92]`; there is no material atlas foot-height drift.
- The directions `front`, `side`, and `back` all point to the same walk row (row 2), and the source spec has no body-turn clip. `look_around` is sourced from `look.mp4`, which does not provide a turn. A real walk-turn needs new, approved turn art; this repair does not label a head-look as a body turn.

## Change and expected movement

The source spec and canonical character metadata now both set the walk to 19 fps. With the existing stride value, the implied root speed becomes `2.09 × 19 = 39.71 px/s`, within the generator's accepted walk range (22–85 px/s). The atlas cycle period is 1.0 second, with the foot anchor remaining within 1 px across its frames.

To reproduce the source measurement from the project root:

```powershell
python asset_pipeline/gen_traced_character.py --probe asset_pipeline/.cache/traced/apoc_survivor_v3/stride.mp4 --moving
```

The clip and source metadata are existing cached inputs; no image or video API request was made. The current source atlas has no genuine turn frames, so this is a walk timing repair rather than a new walk-turn asset.
