# M7 generalization videos

Five STANDARD films were rendered after every actor received the motion-test persona and a foot-locked `performance_plan`. Scene cuts keep a continuing body on the previous plant and slide the next set under those feet. All five joined files are **QC PASS**.

Command:

`python tools/m7/generalization_suite.py scifi_new_60s urban_60s historical_60s scifi_remake_3m full_episode_10m --render-videos`

The published clock is `QUALITY_TIERS["STANDARD"]`: 1280×720 at 24 fps. Each set is one Godot launch through `tools/render_episode3d.py` `godot_command`, then the scene movies are concatenated and muxed with a looping room-tone bed (`renderer/mux.py`, one content track). This take did not edit `performance_rig.gd`, `qc_pipeline.py`, or `motion_tests.py`.

## Delivered files

Probe numbers are from the finished MP4s. QC status is the worst of the per-scene `tools/qc_pipeline.py` reports and the report on the joined file (`qc_delivered.json`). The directory `qc_report.json` stores that worst status. The stance number is the largest planted-foot step in that film's joined telemetry.

| Film | Style | Duration | Size | FPS | Bytes | QC | Worst stance slide |
| --- | --- | ---: | --- | ---: | ---: | --- | --- |
| `outputs/generalization/scifi_new_60s/scifi_new_60s.mp4` | `cinematic_scifi` | 60.0 s | 1280×720 | 24 | 19,063,383 | **PASS** | 0.0020 m/frame, 梅航 left, frame 1230 |
| `outputs/generalization/urban_60s/urban_60s.mp4` | `stylized_urban` | 60.0 s | 1280×720 | 24 | 17,825,710 | **PASS** | 0.0010 m/frame, 郝川 left, frame 742 |
| `outputs/generalization/historical_60s/historical_60s.mp4` | `stylized_historical` | 60.0 s | 1280×720 | 24 | 15,127,920 | **PASS** | 0.0141 m/frame, 沈无忌 left, frame 720 |
| `outputs/generalization/scifi_remake_3m/scifi_remake_3m.mp4` | `cinematic_scifi` | 180.0 s | 1280×720 | 24 | 55,159,403 | **PASS** | 0.0063 m/frame, 周主任 left, frame 2160 |
| `outputs/generalization/full_episode_10m/full_episode_10m.mp4` | `cinematic_scifi` | 600.0 s | 1280×720 | 24 | 187,703,697 | **PASS** | 0.0016 m/frame, 林岚 right, frame 7200 |

Each file has an audio stream. The mux log for each take says 1 content track. That track is the suite room-tone loop. There is no spoken dialogue. Chinese captions from the suite beats are burned into the picture.

`scifi_new_60s` uses corridor, command deck, and med lab. It does not use `anomaly_bay`.

## What changed in this take

The previous STANDARD files failed `cinematic_stance_slide` inside scenes, up to 0.1486 m/frame on the 10-minute corridor run, and the joined 10-minute report recorded 7.4654 m/frame at the cut into the anomaly bay.

- Every preview actor now carries `persona` and a `performance_plan` whose locomotion block is `translation_source: trajectory` and `foot_lock: true`, the same contract the motion tests use. That is what makes Character3D build the performance rig, so the existing stance pin runs.
- At a scene cut, a continuing actor's root stays on the previous plant. The next set, its lights, and any new actors slide so the old mark is not a body jump.
- Facing is a fixed yaw. Tracking a moving partner was turning the body and stepping the soles to a new plant.
- After a walk, if the idle plant is the same width as the walk plant, the next scene yaws and slides that one actor so both soles land on the previous feet. 沈无忌's cut in `historical_60s` is that case: 0.0141 m/frame, inside the 20 mm gate.
- The med-lab handoff scenes still stand the giver and receiver 0.90 m apart before the prop moves. `full_episode_10m` scene 2 (`med_lab`, `diagnostic_wafer_s02`) is **QC PASS**, so the 15 mm cinematic hand check passed. `scifi_remake_3m` scene 2 (`spare_module`) is **QC PASS** as well.
- A continuing actor who enters an anomaly bay, or who stays for the next anomaly-bay scene, is held on the idle plant. The walk that used to finish those scenes pinned a narrower stance (about 0.29–0.44 m) than the idle clip (about 0.625 m). One yaw and a root slide cannot put both soles inside 20 mm, so those walks are not taken. The bay slides under 陈工's plant, onto the apron in front of the core, and 林岚 stands beside him where the camera can see him.
- `scifi_remake_3m` scene 4 (`anomaly_bay`) is **QC PASS**, including `subject_framing`. Both actors stay in frame in that film.

Personas without an approved GLB still use an approved body. 诺拉 and 伊沃 use linlan. 郝川 uses chen. 沈无忌 uses director_zhou. 阿雅 uses linlan.

## QC

A scene PASS is not a film PASS. The film status below is `qc_delivered.json`.

### `scifi_new_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `new_c_*` | corridor | 20.0 | **PASS** |
| `new_k_*` | command_deck | 20.0 | **PASS** |
| `new_m_*` | med_lab | 20.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step in the joined telemetry is **0.0020 m/frame**.

### `urban_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `urban_soft_*` | urban_office | 30.0 | **PASS** |
| `urban_warm_*` | urban_office | 30.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step is **0.0010 m/frame**. The contract folder is in scene 2, and that scene report is PASS.

### `historical_60s` — PASS

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `hist_day_*` | ancient_ruins | 30.0 | **PASS** |
| `hist_back_*` | ancient_ruins | 30.0 | **PASS** |

Joined `cinematic_stance_slide` passed. The largest planted step is **0.0141 m/frame** (14.1 mm), 沈无忌's left foot at frame 720, the cut into the second ruins scene. That is inside the 20 mm gate. The bronze seal is in scene 2, and that scene report is PASS.

### `scifi_remake_3m` — PASS

180.0 s, four scenes. Every scene report is **PASS**. The joined file is **PASS**.

Joined `cinematic_stance_slide` passed. The largest planted step is **0.0063 m/frame**, 周主任's left foot at frame 2160. That sample spans the med-lab scene, which he sits out (1081 frames). Consecutive frames move at most 0.0010 m. 陈工 does not walk on the command deck, so the idle plant is still there at the cut. At frame 3240 both of his soles move **0.0000 m** and his pelvis moves 0.0130 m. The anomaly bay is slid under that plant. Both actors stay in frame on the apron. The spare-module handoff scene passed.

### `full_episode_10m` — PASS

600.0 s, six scene checkpoints, one joined MP4.

| Scene | Set | Seconds | Scene QC |
| --- | --- | ---: | --- |
| `ep_c_*` | corridor | 100.0 | **PASS** |
| `ep_m_*` | med_lab | 100.0 | **PASS** |
| `ep_k_*` | command_deck | 100.0 | **PASS** |
| `ep_r_*` | corridor | 100.0 | **PASS** |
| `ep_b_*` | anomaly_bay | 100.0 | **PASS** |
| `ep_a_*` | anomaly_bay | 100.0 | **PASS** |

- `diagnostic_wafer_s02` is in the med-lab scene. That scene report is **PASS**, so the 15 mm hand check passed.
- The joined stance check's largest sample is **0.0016 m/frame**, 林岚's right foot at frame 7200. That sample spans the command-deck scene, where she is not on screen (2401 frames). Consecutive frames move at most 0.0010 m. At frame 9600, the cut into the first anomaly bay, 陈工's soles move **0.0000 m** and his pelvis moves 0.0042 m. The same is true at frame 12000, the cut between the two anomaly-bay scenes. He stays on the idle plant. The bay slides under him, and 林岚 stands on the apron beside him.
- Scene 5 `subject_framing` passed. 陈工 is not occluded in that bay.
- The joined report has no warnings.

## What this does not claim

All five films passed `qc_delivered.json`. Their worst planted steps are 0.0020, 0.0010, 0.0141, 0.0063, and 0.0016 m/frame.
