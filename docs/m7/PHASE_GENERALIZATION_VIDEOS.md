# M7 generalization videos

Five STANDARD films were rendered from the compiled suites. Every joined file is **QC FAIL**. The only PASS in this note is the command-deck scene report inside `scifi_new_60s`.

Command:

`python tools/m7/generalization_suite.py scifi_new_60s urban_60s historical_60s scifi_remake_3m full_episode_10m --render-videos`

Godot **4.7.2.stable.official.ed1daf0bf**, `--rendering-method gl_compatibility --rendering-driver opengl3`. The player log is OpenGL 3.3.0 on an NVIDIA GeForce RTX 5060 Laptop GPU. No Godot player script was changed for these takes.

The published clock is `QUALITY_TIERS["STANDARD"]`: 1280×720 at 24 fps. Movie Maker records the project viewport at that size. Each set is one Godot launch through `tools/render_episode3d.py` `godot_command`, then the scene movies are concatenated and muxed with a looping room-tone bed (`renderer/mux.py`, one content track).

## Delivered files

Probe numbers are from the finished MP4s. QC status is the worst of the per-scene `tools/qc_pipeline.py` reports and the report on the joined file (`qc_delivered.json`). The directory `qc_report.json` stores that worst status.

| Film | Style | Duration | Size | FPS | Bytes | QC |
| --- | --- | ---: | --- | ---: | ---: | --- |
| `outputs/generalization/scifi_new_60s/scifi_new_60s.mp4` | `cinematic_scifi` | 60.0 s | 1280×720 | 24 | 19,048,425 | **FAIL** |
| `outputs/generalization/urban_60s/urban_60s.mp4` | `stylized_urban` | 60.0 s | 1280×720 | 24 | 17,696,901 | **FAIL** |
| `outputs/generalization/historical_60s/historical_60s.mp4` | `stylized_historical` | 60.0 s | 1280×720 | 24 | 13,932,638 | **FAIL** |
| `outputs/generalization/scifi_remake_3m/scifi_remake_3m.mp4` | `cinematic_scifi` | 180.0 s | 1280×720 | 24 | 47,810,015 | **FAIL** |
| `outputs/generalization/full_episode_10m/full_episode_10m.mp4` | `cinematic_scifi` | 600.0 s | 1280×720 | 24 | 167,595,894 | **FAIL** |

Each file has an audio stream. The mux log for each take says 1 content track. That track is the suite room-tone loop. There is no spoken dialogue. Chinese captions from the suite beats are burned into the picture.

`scifi_new_60s` uses corridor, command deck, and med lab. It does not use `anomaly_bay` and it does not reuse the 30-second anomaly demo shot ids.

## What changed from the preview takes

The previous 640×360 15 fps files failed `audio_sync` because the picture was not 24 fps, and they failed the checks below. These STANDARD takes clear the frame-size and frame-rate part of `audio_sync`.

- Corridor review stills from this take are above the black-frame floor: `frame_000120.png` mean luma 95.72 and `frame_000360.png` mean luma 84.55. The preview stills at 8–11 were the old 15 fps frames.
- 任领航 no longer pops about 7 m at the cut into the corridor walk. The move runs from his dialogue mark toward the airlock, about 7.1 m in 7.5 s, gait `casual`, cruise near 1.01 m/s.
- Command-deck dressing loads: that scene's player result is `props_loaded` 2 and `props_failed` 0. The scene QC report is **PASS**.
- The med-lab handoff is a two-shot of 伊沃 and 梅航 about 0.90 m apart, with `quarantine_tag_s03` in the stage. Subject framing on that scene passed.
- Urban scene 2 carries `contract_folder_s02`. Historical scene 2 carries `bronze_seal_s02`.
- Static dialogue shots are marked `intentional_holds` and the camera still dollies. Freeze detection did not fail the three 60 s files.

Personas without an approved GLB still use an approved body. 诺拉 and 伊沃 use linlan. 郝川 uses chen. 沈无忌 uses director_zhou. 阿雅 uses linlan. Those bodies stay in the sci-fi costumes.

## QC

Joined-file status is **FAIL** on all five. Do not read a scene PASS as a film PASS.

### `scifi_new_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `new_c_*` | corridor | 20.0 | FAIL |
| `new_k_*` | command_deck | 20.0 | **PASS** |
| `new_m_*` | med_lab | 20.0 | FAIL |

- Corridor failure is the walk. `cinematic_stance_slide` reports about 4.1 cm per frame on 任领航 at the step landings (from frame 241). `foot_slide` warns on six isolated walk frames and does not fail by itself.
- Med lab failure is the opening settle: 伊沃's planted feet move about 2.7–3.7 cm per frame on frames 1–5. Framing, exposure, and the quarantine-tag contact checks passed on that scene.

### `urban_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `urban_soft_*` | urban_office | 30.0 | FAIL |
| `urban_warm_*` | urban_office | 30.0 | FAIL |

Both scenes fail only `cinematic_stance_slide`. 诺拉's feet move about 5 cm per frame on the opening frames (scene 1 through frame 5, scene 2 through frame 12) and then hold. The contract folder is in scene 2. Framing and exposure passed.

### `historical_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `hist_day_*` | ancient_ruins | 30.0 | FAIL |
| `hist_back_*` | ancient_ruins | 30.0 | FAIL |

`cinematic_stance_slide` fails in both scenes, on 阿雅 from the first frames and on 沈无忌 where he walks. The daylight walk also has three isolated `foot_slide` warnings. The bronze seal is in scene 2. Framing and exposure passed.

### `scifi_remake_3m` — FAIL

180.0 s, four scenes, all scene reports **FAIL**.

- Corridor and command deck fail on walk stance slide (周主任, 陈工), with isolated foot-slide warnings.
- Med lab fails on 苏医生's opening foot settle.
- Anomaly bay fails `subject_framing` because 林岚 is occluded for the sampled run of that shot, plus a short opening stance slide.

The joined file does not add a prop-teleport failure. `spare_module` is a separate prop id in each scene that uses it.

### `full_episode_10m` — FAIL

600.0 s, six scene checkpoints, one joined MP4. Every scene report is **FAIL**.

- Walks and the corridor run fail stance slide. The run also has a sustained `foot_slide` failure.
- Med lab `diagnostic_wafer_s02` fails hand contact: owner hand gap 0.285 m against the 0.120 m prop check and the 0.015 m cinematic check, on the frames around 1300.
- The joined file has a 1.21 s freeze warning. That warning is not what sets the status to FAIL.

## What this does not claim

These are not delivery-grade films. The joined QC status is FAIL on every file above. A scene PASS is recorded only where that scene's `qc_report.json` status is PASS.
