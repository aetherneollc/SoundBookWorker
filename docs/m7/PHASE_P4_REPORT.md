# M7 P4 Phase Report

The 30-second sample is `outputs/cinematic_demo/sample_30s/sample_30s.mp4`. Godot **4.7.2** (`godot_console.exe`) rendered the STANDARD cinematic tier. Picture and sound below are measured from that file. `python -m unittest tools/m7/test_p5_orchestrator.py -v` — **11 tests, OK**.

## Delivery

| Item | Measured |
|---|---|
| Picture | 1280×720, 24 fps, 30.0 s, **720 frames** |
| Godot wall time | 14.181 s for 720 frames (**50.773 render fps**) |
| Final loudness | **−14.02 LUFS**, **−1.69 dBTP**, LRA 6.5 |
| Characters | `assets/approved/characters/linlan.glb`, `chen.glb` |
| Set | `anomaly_bay`, cold industrial, then red alert |
| Lenses | 36 mm × 20.25 mm gate. Primes 24, 35, 50, 85, 45, 75, 35, 85, 24 |
| Interactions | 11-stage handoff on shot 05, 11-stage socket insert on shot 06 |

Godot’s movie was 721 frames / 30.042 s. `renderer/mux.py --loudnorm` mastered that take to **−13.25 LUFS** and **−0.79 dBTP**, which misses −14 LUFS and the −1 dBTP cap. A follow-up loudnorm (`I=-14`, `TP=-1.5`) trimmed the file to 720 frames and landed on the numbers in the table.

## What the contact sheet shows

Sheet: `outputs/cinematic_demo/sample_30s/SAMPLE_30S_SHEET.jpg`. No subtitles. One frame from the mastered MP4 per shot.

- **01 Establishing.** Wide of the anomaly bay. The core is cyan and the room has depth. A small figure is already visible at the far right.
- **02 Lin Lan enters.** Full-body walk across the floor, silhouette readable against the bay.
- **03 Observes.** She is in the bay in a three-quarter view. It reads as her continuing into the room more than as a held look at the core.
- **04 Chen holds the module.** Tight view of a hand closed on a small glowing cyan module.
- **05 Handoff.** Both actors stand together. The glowing module sits between their hands.
- **06 Insert.** Lin Lan’s hand holds the cyan module up beside her face, toward the core. The module is not visibly seated in a socket.
- **07 Red alert.** Same wide as the start of the shot, now with the core and the practicals red. A frame 0.25 s before the onset (`frames/shot_07_cyan.jpg`) is still cyan; 0.45 s after (`frames/shot_07_red.jpg`) is red. Both people are standing. Sparks are not obvious in these stills.
- **08 Startled.** Close view of Lin Lan’s face and shoulders under the red practical. The face stays near idle; the flinch is small.
- **09 Suspense wide.** Both figures are small in the red bay, with the core glowing behind them.

Alert timing in `stage3d.json`: `alarm_sfx` at frame 504 (21.0 s). The cyan hold on shot 07 lasts until frame 518 (21.58 s); `red_alert`, emissive, and sparks run from 518 through 720.

## Audio

Built by `SoundDirector` for `anomaly_bay`, then `python renderer/mux.py silent.avi audio_stage.json sample_30s.mp4 --loudnorm`.

- Room and ambience: Kenney `spaceEngineLarge_000.ogg`, `engineCircular_000.ogg`.
- Insert hit: Kenney `impactMetal_004.ogg`. Alert energy bed: Kenney `forceField_000.ogg`.
- 26 footsteps, synced from `qc_telemetry.json` foot plants. The Kenney library has no footstep files, so those hits are procedural.
- Handoff contact: procedural `module_detach`. Alert alarm: procedural `alarm_klaxon`, because the alarm role has no Kenney file. It starts at the cyan-to-red onset (21583 ms).
- Music: procedural tension bed. No dialogue.

Plan: `outputs/cinematic_demo/sample_30s/sound_plan.json`. Levels: `audio_master.json`.

## QC

`qc_report.json` status **FAILED**. All **9** shots failed technical QC and exhausted 3 retries. Artistic and narrative tiers were skipped on the hard block.

Every shot fails `asset_license_gate`: `ASSET_LICENSES` has `production_allowed != True` for both `linlan.glb` and `chen.glb`.

Additional fails on the action shots:

- `prop_contact` on shots 04, 05, and 06.
- `subject_framing` and `cinematic_stance_slide` on shots 05 and 06.
- `cinematic_prop_contact`, `cinematic_socket_insertion` on shot 06.

`interaction_audit.json`: `causal_chain_valid` true, `device_online` true, max handoff contact error **436.2 mm**, socket insert error **2.323 m**. The chain is marked valid while the module is still far from the socket. That matches shot 06, where the module stays in her hand.

## Files

- `outputs/cinematic_demo/sample_30s/ir/01_story_beats.json` through `07_render_plan.json`
- `outputs/cinematic_demo/sample_30s/stage3d.json`
- `outputs/cinematic_demo/sample_30s/sample_30s.mp4`
- `outputs/cinematic_demo/sample_30s/SAMPLE_30S_SHEET.jpg`
- `outputs/cinematic_demo/sample_30s/qc_report.json`
- `outputs/cinematic_demo/sample_30s/interaction_audit.json`

## Remaining defects

- The license registry does not mark the approved character GLBs as production-allowed, so the orchestrator cannot pass the sample.
- The socket insert misses by 2.32 m. Shot 06 shows the module raised, not locked into the core.
- Handoff contact error is 436 mm even though both people and the module share the shot 05 frame.
- Shot 03 does not hold a clear eyeline on the core. Shot 08’s startle is a mild face, not a recoil.
- Shot 07’s sampled frames do not show a distinct spark burst.
- Footsteps and the klaxon are procedural. Only ambience, room tone, the metal insert, and the force-field bed are Kenney files.
- `mux.py --loudnorm` alone did not hit −14 LUFS or −1 dBTP; the published file needed a second measured pass and a one-frame trim.
