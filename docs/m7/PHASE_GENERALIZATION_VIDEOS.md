# M7 generalization videos

Five STANDARD films were rendered again after idle foot pinning landed in `performance_rig.gd`, and after the suite staging for the wafer hold and the remake anomaly bay. Every joined file is **QC FAIL**. The only PASS in this note is the command-deck scene report inside `scifi_new_60s`.

Command:

`python tools/m7/generalization_suite.py scifi_new_60s urban_60s historical_60s scifi_remake_3m full_episode_10m --render-videos`

Godot **4.7.2.stable.official.ed1daf0bf**, `--rendering-method gl_compatibility --rendering-driver opengl3`. The player log is OpenGL 3.3.0 on an NVIDIA GeForce RTX 5060 Laptop GPU. This take did not edit `performance_rig.gd` or any QC threshold.

The published clock is `QUALITY_TIERS["STANDARD"]`: 1280×720 at 24 fps. Movie Maker records the project viewport at that size. Each set is one Godot launch through `tools/render_episode3d.py` `godot_command`, then the scene movies are concatenated and muxed with a looping room-tone bed (`renderer/mux.py`, one content track).

## Delivered files

Probe numbers are from the finished MP4s. QC status is the worst of the per-scene `tools/qc_pipeline.py` reports and the report on the joined file (`qc_delivered.json`). The directory `qc_report.json` stores that worst status.

| Film | Style | Duration | Size | FPS | Bytes | QC |
| --- | --- | ---: | --- | ---: | ---: | --- |
| `outputs/generalization/scifi_new_60s/scifi_new_60s.mp4` | `cinematic_scifi` | 60.0 s | 1280×720 | 24 | 19,049,305 | **FAIL** |
| `outputs/generalization/urban_60s/urban_60s.mp4` | `stylized_urban` | 60.0 s | 1280×720 | 24 | 17,698,229 | **FAIL** |
| `outputs/generalization/historical_60s/historical_60s.mp4` | `stylized_historical` | 60.0 s | 1280×720 | 24 | 13,932,638 | **FAIL** |
| `outputs/generalization/scifi_remake_3m/scifi_remake_3m.mp4` | `cinematic_scifi` | 180.0 s | 1280×720 | 24 | 50,224,014 | **FAIL** |
| `outputs/generalization/full_episode_10m/full_episode_10m.mp4` | `cinematic_scifi` | 600.0 s | 1280×720 | 24 | 176,145,658 | **FAIL** |

Each file has an audio stream. The mux log for each take says 1 content track. That track is the suite room-tone loop. There is no spoken dialogue. Chinese captions from the suite beats are burned into the picture.

`scifi_new_60s` uses corridor, command deck, and med lab. It does not use `anomaly_bay` and it does not reuse the 30-second anomaly demo shot ids.

## What changed in this take

The previous STANDARD files failed `cinematic_stance_slide` at about 4 to 5 cm per frame, the 10-minute med lab failed the wafer hold at 0.285 m, and the 3-minute anomaly bay occluded 林岚. This take keeps the same STANDARD clock.

- The wafer handoff now stands 苏医生 and 林岚 0.90 m apart. 陈工 is parked off that pair, clear of the diagnostic bed. `diagnostic_wafer_s02` passes both hand-contact checks on the med-lab scene report: the 0.120 m prop check and the 0.015 m cinematic check.
- The remake anomaly bay stands 林岚 and 陈工 on the entry apron, in front of the core, 1.15 m apart. That scene's `subject_framing` report is PASS. The core no longer hides one of them.
- Idle foot pinning did not clear `cinematic_stance_slide`. Opening settles are still about 6.8 to 7.0 cm per frame on the first frames, and walks still slide the stance foot at the step landings.
- The worst measurement inside a single scene is **0.1486 m/frame** (14.86 cm): 林岚's right stance foot at frame 602 of the 10-minute corridor run. The joined 10-minute report also records 7.4654 m/frame at frame 9600. That sample is the cut from the corridor into the anomaly bay, where the concatenated telemetry compares feet that were in different rooms.

Personas without an approved GLB still use an approved body. 诺拉 and 伊沃 use linlan. 郝川 uses chen. 沈无忌 uses director_zhou. 阿雅 uses linlan. Those bodies stay in the sci-fi costumes.

## QC

Joined-file status is **FAIL** on all five. Do not read a scene PASS as a film PASS.

### `scifi_new_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `new_c_*` | corridor | 20.0 | FAIL |
| `new_k_*` | command_deck | 20.0 | **PASS** |
| `new_m_*` | med_lab | 20.0 | FAIL |

- Corridor failure is the walk. `cinematic_stance_slide` peaks at 0.0592 m/frame on 任领航 at the step landings (from frame 241). `foot_slide` warns on six isolated walk frames and does not fail by itself.
- Med lab failure is the opening settle: 伊沃's planted feet move 0.0500 to 0.0686 m/frame on frames 1–5. Framing, exposure, and the quarantine-tag contact checks passed on that scene.

### `urban_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `urban_soft_*` | urban_office | 30.0 | FAIL |
| `urban_warm_*` | urban_office | 30.0 | FAIL |

Both scenes fail only `cinematic_stance_slide`. 诺拉's feet move about 0.068 m/frame on the opening frames (scene 1 through frame 5, scene 2 through frame 12, peak 0.0684 m/frame) and then hold. The contract folder is in scene 2. Framing and exposure passed.

### `historical_60s` — FAIL

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `hist_day_*` | ancient_ruins | 30.0 | FAIL |
| `hist_back_*` | ancient_ruins | 30.0 | FAIL |

`cinematic_stance_slide` fails in both scenes. The daylight walk peaks at 0.0700 m/frame on 沈无忌 and has three isolated `foot_slide` warnings. The backlit scene fails on 阿雅's opening settle, peak 0.0674 m/frame. The bronze seal is in scene 2. Framing and exposure passed.

### `scifi_remake_3m` — FAIL

180.0 s, four scenes, all scene reports **FAIL**. The only failing check in each scene is `cinematic_stance_slide`.

- Corridor peaks at 0.1068 m/frame on 周主任 during the walk, with isolated foot-slide warnings.
- Med lab fails on 苏医生's opening foot settle, peak 0.0687 m/frame on frame 1. The spare-module contact checks passed.
- Command deck fails on 陈工's opening settle and on the walk, peak 0.0752 m/frame.
- Anomaly bay `subject_framing` passed. Both actors stay in frame. The remaining failure is 林岚's opening settle, peak 0.0701 m/frame on frames 1–7.

The joined file does not add a prop-teleport failure. `spare_module` is a separate prop id in each scene that uses it.

### `full_episode_10m` — FAIL

600.0 s, six scene checkpoints, one joined MP4. Every scene report is **FAIL**.

- Walks fail stance slide. The corridor walk peaks at 0.1068 m/frame on 陈工. The corridor run peaks at 0.1486 m/frame on 林岚 at frame 602, and that run also has a sustained `foot_slide` failure.
- Med lab `diagnostic_wafer_s02` hand contact passed. The scene still fails stance slide: 苏医生's right foot moves 0.0686 m/frame on the opening frames, and again at the beat turns on frames 600 and 1800.
- Anomaly bay framing passed in both scenes. They still fail stance slide, peak 0.0700 m/frame.
- The joined file has a 1.21 s freeze warning. That warning is not what sets the status to FAIL.
- The joined `cinematic_stance_slide` check's largest sample is 7.4654 m/frame on 林岚 at frame 9600. The same check spikes at frames 2400, 7200, and 12000. Those frames are the scene cuts in the concatenated telemetry.

## What this does not claim

These are not delivery-grade films. The joined QC status is FAIL on every file above. A scene PASS is recorded only where that scene's `qc_report.json` status is PASS.

The worst measurement that still fails inside one scene is the corridor run: **0.1486 m/frame** stance-foot slide. The worst number written in a joined `qc_delivered.json` is **7.4654 m/frame**, at the 10-minute film's cut into the anomaly bay.
